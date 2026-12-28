package qdrant

import (
	"context"
	"github.com/Tencent/WeKnora/internal/types"
	q "github.com/qdrant/go-client/qdrant"
	"google.golang.org/protobuf/proto"
	"math"
	"testing"
	"time"
)

func TestSTLDenseParams(t *testing.T) {
	old := stlDense
	defer func() { stlDense = old }()
	stlDense = ""
	p := types.RetrieveParams{TopK: 100, KnowledgeBaseIDs: []string{"k"}, KnowledgeIDs: []string{"doc"}, Embedding: make([]float32, 384)}
	if stlDenseParams(p) != nil {
		t.Fatal("default")
	}
	stlDense = "wide"
	for k, want := range map[int]uint64{1: 128, 100: 400, 500: 1024} {
		p.TopK = k
		got := stlDenseParams(p)
		if got == nil || got.GetHnswEf() != want || got.Exact != nil {
			t.Fatal("unexpected scan")
		}
	}
	for _, mutate := range []func(*types.RetrieveParams){
		func(x *types.RetrieveParams) { x.KnowledgeBaseIDs = nil },
		func(x *types.RetrieveParams) { x.KnowledgeIDs = nil },
		func(x *types.RetrieveParams) { x.TopK = 501 },
		func(x *types.RetrieveParams) { x.Embedding = nil },
	} {
		test := p
		mutate(&test)
		if stlDenseParams(test) != nil {
			t.Fatal("scope")
		}
	}
}

// Full scan is a diagnostic in this test binary. It never ships in the server.
func denseControl(ctx context.Context, repo *qdrantRepository, name string, p types.RetrieveParams,
	allowed map[string]bool, vector []float32, rotation int, check func(bool), result map[string]any) {
	check(len(vector) == 384 && rotation >= 0 && rotation < 3)
	for _, v := range vector {
		check(!math.IsNaN(float64(v)) && !math.IsInf(float64(v), 0))
	}
	p.Embedding = vector
	for i := 0; i < 3; i++ {
		mode := []string{"default", "wide", "exact"}[(rotation+i)%3]
		stlDense = mode
		started := time.Now()
		ids := []string{}
		scores := []float64{}
		if mode == "exact" {
			hits, e := repo.client.Query(ctx, &q.QueryPoints{
				CollectionName: name, Query: q.NewQuery(vector...), Filter: repo.getBaseFilter(p),
				Limit: proto.Uint64(uint64(p.TopK)), ScoreThreshold: proto.Float32(0),
				Params:      &q.SearchParams{Exact: proto.Bool(true), Quantization: &q.QuantizationSearchParams{Ignore: proto.Bool(true)}},
				WithPayload: q.NewWithPayload(true)})
			check(e == nil)
			for _, h := range hits {
				data := h.Payload
				check(allowed[data[fieldKnowledgeID].GetStringValue()] &&
					data[fieldKnowledgeBaseID].GetStringValue() == p.KnowledgeBaseIDs[0] &&
					data[fieldChunkID].GetStringValue() == h.Id.GetUuid() && data[fieldSourceID].GetStringValue() == h.Id.GetUuid())
				ids = append(ids, h.Id.GetUuid())
				scores = append(scores, float64(h.Score))
			}
		} else {
			rows, e := repo.VectorRetrieve(ctx, p)
			check(e == nil && len(rows) == 1 && rows[0].Error == nil)
			for _, v := range rows[0].Results {
				check(allowed[v.KnowledgeID] && v.KnowledgeBaseID == p.KnowledgeBaseIDs[0] && v.SourceID == v.ChunkID)
				ids = append(ids, v.ChunkID)
				scores = append(scores, float64(v.Score))
			}
		}
		result[mode+"_us"] = time.Since(started).Microseconds()
		result[mode] = ids
		result[mode+"_scores"] = scores
	}
}
