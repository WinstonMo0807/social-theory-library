package qdrant

import (
	"context"
	"encoding/json"
	"io"
	"os"
	"testing"

	"github.com/Tencent/WeKnora/internal/logger"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/qdrant/go-client/qdrant"
)

// Only the caller talks to Standard. Simulate the SDK's Scroll response
// with the complete, source-verified OR set returned by the authorized API.
// No target labels, credentials, access to the real storage driver or HTTP.
func TestSTLReplay(t *testing.T) {
	if os.Getenv("STL_REPLAY") != "1" {
		t.Skip("isolated replay only")
	}
	logger.SetOutput(io.Discard)
	defer logger.SetOutput(os.Stdout)
	save := stlKeyword
	defer func() { stlKeyword = save }()
	stlKeyword = "on"
	dec := json.NewDecoder(os.Stdin)
	enc := json.NewEncoder(os.Stdout)
	var points []*qdrant.RetrievedPoint
	harness := newKeywordsTestHarness(t, []string{"vectors_384"}, func(name string) ([]*qdrant.RetrievedPoint, error) { return points, nil })
	for {
		var req struct {
			Query   string
			Allowed []string
			Pool    []struct{ Chunk, Content string }
			Vector  []string
		}
		if err := dec.Decode(&req); err == io.EOF {
			return
		} else if err != nil {
			t.Fatal("invalid input")
		}
		params := types.RetrieveParams{TopK: 100, Query: req.Query, KnowledgeBaseIDs: []string{"public-pilot"}, KnowledgeIDs: req.Allowed}
		width, ok := stlWindow(params)
		if !ok || len(req.Pool) > int(width) || len(req.Vector) > 100 {
			t.Fatal("outside pilot")
		}
		points = nil
		for _, v := range req.Pool {
			points = append(points, keywordHitPoint(v.Chunk, v.Content))
		}
		ctx := context.Background()
		result, err := harness.repo.KeywordsRetrieve(ctx, params)
		if err != nil || len(result) != 1 || result[0].Error != nil || len(result[0].Results) != min(100, len(points)) {
			t.Fatal("invalid keyword replay")
		}
		keys := func(rows []*types.IndexWithScore) []string {
			out := []string{}
			for _, h := range rows[:min(20, len(rows))] {
				out = append(out, h.ChunkID)
			}
			return out
		}
		kw := result[0].Results
		out := map[string][]string{"patched": keys(kw)}
		if len(req.Vector) > 0 {
			vec := make([]*types.IndexWithScore, len(req.Vector))
			for i, k := range req.Vector {
				vec[i] = &types.IndexWithScore{ChunkID: k, Score: 1 - float64(i)/101}
			}
			// Only rank is consumed by RRF. Preserve the order returned by vector-only search.
			out["patched_mix"] = keys(fuseOrDeduplicate(ctx, [][]*types.IndexWithScore{vec}, [][]*types.IndexWithScore{kw}, nil))
		}
		if err := enc.Encode(out); err != nil {
			t.Fatal("output closed")
		}
	}
}
