package qdrant

// Local Standard engine integration fixture. Never linked into the server.
// No KB, tenant, token, model, security setting or source record is created.
import (
	"context"
	"encoding/json"
	"github.com/Tencent/WeKnora/internal/logger"
	"github.com/Tencent/WeKnora/internal/types"
	q "github.com/qdrant/go-client/qdrant"
	"google.golang.org/protobuf/proto"
	"io"
	"math"
	"os"
	"regexp"
	"testing"
	"time"
)

type shelfPoint struct {
	ID, Edition, Revision, Text string
	Vector                      []float32
}
type shelfRequest struct {
	Op, Query string
	Allowed   []string
	Points    []shelfPoint
	Vector    []float32
}

func TestSTLPrivateShelf(t *testing.T) {
	if os.Getenv("STL_SHELF") != "local-verified" {
		t.Skip("private integration test")
	}
	logger.SetOutput(io.Discard)
	in, out := json.NewDecoder(os.Stdin), json.NewEncoder(os.Stdout)
	var init struct {
		Base, ServiceKey string
		Create           bool
	}
	check := func(ok bool, step string) {
		if !ok {
			t.Fatal(step)
		}
	}
	check(in.Decode(&init) == nil && regexp.MustCompile("^stleval_[a-f0-9]{32}$").MatchString(init.Base) && init.ServiceKey != "", "private namespace")
	t.Setenv(envQdrantCollection, init.Base)
	c, err := q.NewClient(&q.Config{Host: "127.0.0.1", Port: 59444, APIKey: init.ServiceKey})
	check(err == nil, "client")
	defer c.Close()
	ctx := context.Background()
	repo := NewQdrantRetrieveEngineRepository(c, nil).(*qdrantRepository)
	name := repo.getCollectionName(384)
	check(name == init.Base+"_384", "dimension")
	exists, err := c.CollectionExists(ctx, name)
	check(err == nil && exists != init.Create, "unexpected previous collection")
	if init.Create {
		check(repo.ensureCollection(ctx, 384) == nil, "create")
	}
	emit := func(v any) { check(out.Encode(v) == nil, "reply") }
	emit(map[string]bool{"ready": true})
	for {
		var r shelfRequest
		if err := in.Decode(&r); err == io.EOF {
			return
		} else {
			check(err == nil, "request")
		}
		switch r.Op {
		case "count":
			n, e := c.Count(ctx, &q.CountPoints{CollectionName: name, Exact: proto.Bool(true)})
			check(e == nil, "count")
			emit(n)
		case "append":
			check(len(r.Points) > 0 && len(r.Points) <= 128, "batch size")
			ids := []*q.PointId{}
			expected := map[string]*q.PointStruct{}
			for _, p := range r.Points {
				check(len(p.Vector) == 384 && p.Text != "" && p.ID != "" && p.Edition != "" && p.Revision != "" && expected[p.ID] == nil, "point")
				info := &types.IndexInfo{Content: p.Text, SourceID: p.ID, ChunkID: p.ID, KnowledgeID: p.Edition, KnowledgeBaseID: init.Base, TagID: p.Revision, SourceType: types.ChunkSourceType, IsEnabled: true}
				emb := toQdrantVectorEmbedding(info, map[string]any{fieldEmbedding: map[string][]float32{p.ID: p.Vector}})
				id := q.NewID(p.ID)
				point := &q.PointStruct{Id: id, Vectors: q.NewVectors(emb.Embedding...), Payload: createPayload(emb)}
				check(point.Payload[fieldContent].GetStringValue() == p.Text, "content changed")
				ids = append(ids, id)
				expected[p.ID] = point
			}
			// Upstream BatchSave creates random point IDs on retries. Use the STL
			// document UUID and append missing points only, with exact readback.
			get := func() map[string]bool {
				rows, e := c.Get(ctx, &q.GetPoints{CollectionName: name, Ids: ids, WithPayload: q.NewWithPayload(true), WithVectors: q.NewWithVectors(true)})
				check(e == nil, "read")
				found := map[string]bool{}
				for _, row := range rows {
					key := row.Id.GetUuid()
					point := expected[key]
					check(!found[key] && point != nil && len(row.Payload) == len(point.Payload), "unknown point")
					for k, v := range point.Payload {
						check(proto.Equal(v, row.Payload[k]), "payload")
					}
					a, b := row.Vectors.GetVector(), point.Vectors.GetVector()
					x, y := a.GetData(), b.GetData()
					if len(x) == 0 {
						x = a.GetDense().GetData()
					}
					if len(y) == 0 {
						y = b.GetDense().GetData()
					}
					check(len(x) == 384 && len(y) == 384, "shape")
					sum := 0.0
					for _, v := range y {
						sum += float64(v) * float64(v)
					}
					for i, v := range y {
						check(math.Abs(float64(x[i])-float64(v)/math.Sqrt(sum)) <= 0.00001, "component")
					}
					found[key] = true
				}
				return found
			}
			existing := get()
			add := []*q.PointStruct{}
			for _, id := range ids {
				if !existing[id.GetUuid()] {
					add = append(add, expected[id.GetUuid()])
				}
			}
			if len(add) > 0 {
				_, e := c.Upsert(ctx, &q.UpsertPoints{CollectionName: name, Wait: proto.Bool(true), Points: add})
				check(e == nil && len(get()) == len(ids), "append/readback")
			}
			emit(map[string]int{"added": len(add), "verified": len(ids)})
		case "search":
			check(len(r.Allowed) > 0 && len(r.Allowed) <= 58 && r.Query != "", "scope")
			allowed := map[string]bool{}
			for _, k := range r.Allowed {
				check(k != "" && !allowed[k], "edition")
				allowed[k] = true
			}
			params := types.RetrieveParams{Query: r.Query, KnowledgeBaseIDs: []string{init.Base}, KnowledgeIDs: r.Allowed, TopK: 100, Embedding: r.Vector, Threshold: 0}
			result := map[string][]string{}
			times := map[string]int64{}
			run := func(key string, fn func() ([]*types.RetrieveResult, error)) []*types.IndexWithScore {
				start := time.Now()
				rows, e := fn()
				times[key] = time.Since(start).Microseconds()
				check(e == nil && len(rows) == 1 && rows[0].Error == nil, "engine")
				result[key] = []string{}
				for _, v := range rows[0].Results {
					check(allowed[v.KnowledgeID] && v.KnowledgeBaseID == init.Base && v.SourceID == v.ChunkID, "scope escape")
					result[key] = append(result[key], v.ChunkID)
				}
				return rows[0].Results
			}
			kw := func() ([]*types.RetrieveResult, error) { return repo.KeywordsRetrieve(ctx, params) }
			stlKeyword = ""
			a := run("original", kw)
			stlKeyword = "on"
			b := run("patched", kw)
			if len(r.Vector) > 0 {
				check(len(r.Vector) == 384, "query vector")
				v := run("dense", func() ([]*types.RetrieveResult, error) { return repo.VectorRetrieve(ctx, params) })
				for label, rows := range map[string][]*types.IndexWithScore{"native": a, "candidate": b} {
					result[label] = []string{}
					copyRows := func(src []*types.IndexWithScore) [][]*types.IndexWithScore {
						dst := []*types.IndexWithScore{}
						for _, row := range src {
							copy := *row
							dst = append(dst, &copy)
						}
						return [][]*types.IndexWithScore{dst}
					}
					for _, h := range fuseOrDeduplicate(ctx, copyRows(v), copyRows(rows), nil) {
						result[label] = append(result[label], h.ChunkID)
					}
				}
			}
			emit(map[string]any{"ids": result, "us": times})
		default:
			t.Fatal("unsupported operation")
		}
	}
}
