package qdrant

import (
	"math"
	"testing"

	"github.com/Tencent/WeKnora/internal/types"
)

func TestSTLWindow(t *testing.T) {
	save := stlKeyword
	defer func() { stlKeyword = save }()
	p := types.RetrieveParams{Query: "观察单位", TopK: 100, KnowledgeBaseIDs: []string{"a"}, KnowledgeIDs: make([]string, 628)}
	for _, c := range []struct {
		mode    string
		n, kbs  int
		want    uint32
		enabled bool
	}{
		{"", 628, 1, 100, false}, {"on", 628, 0, 100, false}, {"audit", 628, 2, 100, false},
		{"on", 0, 1, 100, false}, {"on", 1025, 1, 100, false}, {"audit", 628, 1, 500, true}, {"on", 413, 1, 413, true}, {"on", 2, 1, 100, true},
	} {
		stlKeyword = c.mode
		p.KnowledgeIDs = make([]string, c.n)
		p.KnowledgeBaseIDs = make([]string, c.kbs)
		if got, ok := stlWindow(p); got != c.want || ok != c.enabled {
			t.Fatal(c, got, ok)
		}
	}
}

func TestSTLKeyword(t *testing.T) {
	p := types.RetrieveParams{Query: "观察单位", TopK: 2}
	hits := []*types.IndexWithScore{
		{Content: "观察观察观察", ChunkID: "a"},
		{Content: "单位与观察", ChunkID: "c"},
		{Content: "单位与观察", ChunkID: "b"},
		{Content: "经验材料的观察单位与例外", ChunkID: "z"},
	}
	stlRank(p, []string{"观察", "单位"}, hits)
	if hits[0].ChunkID != "z" || hits[1].ChunkID != "b" || hits[2].ChunkID != "c" {
		t.Fatal("phrase / term coverage / tie")
	}
	for _, h := range hits {
		if h.Score < 0 || h.Score > 1 || math.IsNaN(h.Score) {
			t.Fatal(h.Score)
		}
	}
	stlRank(p, nil, nil)
	hits = []*types.IndexWithScore{{Content: "甲"}, {Content: "a Beta test"}}
	stlRank(types.RetrieveParams{Query: "BETA"}, []string{"beta"}, hits)
	if hits[0].Content != "a Beta test" {
		t.Fatal("case folding")
	}
	stlRank(p, nil, hits)
	if hits[1].Score != 1 {
		t.Fatal("no literal tokens")
	}
}
