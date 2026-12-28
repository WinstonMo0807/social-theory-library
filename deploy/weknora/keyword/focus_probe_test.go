// Read-only local integration driver. Count controls are independent of search.
package qdrant

import (
	"context"
	"encoding/json"
	"io"
	"os"
	"regexp"
	"testing"
	"time"

	"github.com/Tencent/WeKnora/internal/logger"
	"github.com/Tencent/WeKnora/internal/types"
	q "github.com/qdrant/go-client/qdrant"
	"google.golang.org/protobuf/proto"
)

func TestSTLFocusProbe(t *testing.T) {
	if os.Getenv("STL_FOCUS") != "read-only" {
		t.Skip("isolated study only")
	}
	logger.SetOutput(io.Discard)
	in, out := json.NewDecoder(os.Stdin), json.NewEncoder(os.Stdout)
	check := func(ok bool) {
		if !ok {
			t.Fatal("invalid read-only probe")
		}
	}
	var init struct{ Base, ServiceKey string }
	check(in.Decode(&init) == nil && regexp.MustCompile("^stleval_[a-f0-9]{32}$").MatchString(init.Base) && init.ServiceKey != "")
	t.Setenv(envQdrantCollection, init.Base)
	c, err := q.NewClient(&q.Config{Host: "127.0.0.1", Port: 59444, APIKey: init.ServiceKey})
	check(err == nil)
	defer c.Close()
	repo := NewQdrantRetrieveEngineRepository(c, nil).(*qdrantRepository)
	name := repo.getCollectionName(384)
	check(name == init.Base+"_384")
	emit := func(v any) { check(out.Encode(v) == nil) }
	count := func(ctx context.Context, f *q.Filter) uint64 {
		n, e := c.Count(ctx, &q.CountPoints{CollectionName: name, Filter: f, Exact: proto.Bool(true)})
		check(e == nil)
		return n
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	emit(count(ctx, nil))
	cancel()
	for {
		var r struct {
			Query            string
			Allowed, Targets []string
		}
		if err := in.Decode(&r); err == io.EOF {
			return
		} else {
			check(err == nil)
		}
		check(len(r.Allowed) > 0 && len(r.Allowed) <= 58 && r.Query != "" && len(r.Targets) <= 64)
		allowed := map[string]bool{}
		for _, id := range r.Allowed {
			check(id != "" && !allowed[id])
			allowed[id] = true
		}
		p := types.RetrieveParams{Query: r.Query, KnowledgeBaseIDs: []string{init.Base}, KnowledgeIDs: r.Allowed, TopK: 100}
		result := map[string]any{}
		ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
		if len(r.Targets) > 0 {
			// Diagnostics after unsealing only. No focus search, ranking or mutation.
			ids := []*q.PointId{}
			for _, id := range r.Targets {
				ids = append(ids, q.NewID(id))
			}
			f := repo.getBaseFilter(p)
			restricted := func() uint64 {
				x := proto.Clone(f).(*q.Filter)
				x.Must = append(x.Must, q.NewHasID(ids...))
				return count(ctx, x)
			}
			check(restricted() == uint64(len(ids)))
			tokens := tokenizeQuery(r.Query)
			for _, s := range tokens {
				f.Should = append(f.Should, q.NewMatchText(fieldContent, s))
			}
			if len(tokens) == 0 {
				f.Must = append(f.Must, q.NewMatchText(fieldContent, r.Query))
			}
			result["eligible"] = restricted()
			result["total"] = count(ctx, f)
			result["tokens"] = len(tokens)
			rows, e := c.Scroll(ctx, &q.ScrollPoints{CollectionName: name, Filter: f, Limit: proto.Uint32(100), WithPayload: q.NewWithPayload(false)})
			check(e == nil)
			prefix := []string{}
			for _, row := range rows {
				prefix = append(prefix, row.Id.GetUuid())
			}
			result["prefix"] = prefix
		} else {
			run := func(label, kw, focus string) {
				stlKeyword, stlFocus = kw, focus
				before := time.Now()
				rows, e := repo.KeywordsRetrieve(ctx, p)
				result[label+"_us"] = time.Since(before).Microseconds()
				check(e == nil && len(rows) == 1 && rows[0].Error == nil)
				ids := []string{}
				for _, v := range rows[0].Results {
					check(allowed[v.KnowledgeID] && v.KnowledgeBaseID == init.Base && v.SourceID == v.ChunkID)
					ids = append(ids, v.ChunkID)
				}
				result[label] = ids
			}
			run("original", "", "")
			run("patched", "on", "")
			run("focused", "on", "on")
		}
		cancel()
		emit(result)
	}
}
