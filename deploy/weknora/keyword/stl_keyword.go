// Optional overlay for WeKnora v0.9.1's Qdrant document retriever.
// Built only in the isolated, one-public-chunk-per-document trial.
package qdrant

import (
	"fmt"
	"math"
	"os"
	"sort"
	"strings"
	"unicode/utf8"

	"github.com/Tencent/WeKnora/internal/types"
)

// Unset in an ordinary build. "audit" adds counts only, without text or IDs.
var stlKeyword string

func stlWindow(p types.RetrieveParams) (uint32, bool) {
	n := len(p.KnowledgeIDs)
	if (stlKeyword != "on" && stlKeyword != "audit") || len(p.KnowledgeBaseIDs) != 1 ||
		n < 1 || n > 1024 || p.TopK < 1 || p.TopK > 500 || strings.TrimSpace(p.Query) == "" ||
		utf8.RuneCountInString(p.Query) > 512 {
		return uint32(p.TopK), false
	}
	// Never widen the original filter. Respect the service's 500-candidate ceiling.
	return uint32(max(p.TopK, min(n, 500))), true
}

// Rank the authorized OR pool before truncation. Approximate BM25 with
// substring frequencies and code-point lengths. DF is local to this pool.
func stlRank(p types.RetrieveParams, terms []string, hits []*types.IndexWithScore) {
	n := len(hits)
	query := strings.ToLower(strings.TrimSpace(p.Query))
	if stlKeyword == "audit" {
		stlProbe(p.TopK, query, hits)
	}
	if n == 0 {
		return
	}
	if len(terms) == 0 {
		terms = []string{query}
	}
	texts := make([]string, n)
	lengths := make([]float64, n)
	total := 0.0
	for i, h := range hits {
		texts[i] = strings.ToLower(h.Content)
		lengths[i] = float64(max(1, utf8.RuneCountInString(texts[i])))
		total += lengths[i]
		h.Score = 0
	}
	avg := total / float64(n)
	freq := make([]int, n)
	bound := 0.0
	for _, term := range terms {
		if term == "" {
			continue
		}
		df := 0
		for i, text := range texts {
			freq[i] = strings.Count(text, term)
			if freq[i] > 0 {
				df++
			}
		}
		if df == 0 {
			continue
		}
		idf := math.Log1p((float64(n-df) + 0.5) / (float64(df) + 0.5))
		bound += idf * 2.2
		for i, tf := range freq {
			if tf > 0 {
				f := float64(tf)
				hits[i].Score += idf * 2.2 * f / (f + 1.2*(0.25+0.75*lengths[i]/avg))
			}
		}
	}
	// A contiguous phrase outranks a bag of the same words. Keep scores
	// comparable within this list only. Hybrid search still uses upstream RRF.
	best := 0.0
	for i, h := range hits {
		if strings.Contains(texts[i], query) {
			h.Score += bound + 1
		}
		best = max(best, h.Score)
	}
	if best > 0 {
		for _, h := range hits {
			h.Score /= best
		}
	} else {
		// The engine may stem or normalize a token that does not occur literally.
		for _, h := range hits {
			h.Score = 1
		}
	}
	sort.SliceStable(hits, func(i, j int) bool {
		if hits[i].Score == hits[j].Score {
			return hits[i].ChunkID < hits[j].ChunkID
		}
		return hits[i].Score > hits[j].Score
	})
}

// For a unique literal in one collection, reconstruct the position in the
// original Scroll prefix and the service's equal-score ChunkID ordering.
func stlProbe(k int, query string, hits []*types.IndexWithScore) {
	count, offset, tied := 0, 0, 0
	for i, h := range hits {
		if strings.Contains(strings.ToLower(h.Content), query) {
			count++
			offset = i + 1
		}
	}
	if count == 1 && offset <= k {
		tied = 1
		for _, v := range hits[:min(k, len(hits))] {
			if v.ChunkID < hits[offset-1].ChunkID {
				tied++
			}
		}
	}
	fmt.Fprintf(os.Stderr, "STL_POOL_V1 %d %d %d %d %d\n", k, len(hits), count, offset, tied)
}
