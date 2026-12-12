package sqlite

import (
	"context"
	"fmt"
	"strings"
	"testing"

	"github.com/Tencent/WeKnora/internal/infrastructure/chunker"
	"github.com/Tencent/WeKnora/internal/types"
	"github.com/stretchr/testify/require"
)

// TestSTLSynthetic runs inside a disposable WeKnora checkout with its SQLite test harness.
func TestSTLSynthetic(t *testing.T) {
	repo := newSQLiteRetrieverTestRepository(t)
	require.True(t, repo.db.Migrator().HasTable("lite_embeddings_fts"))
	type loc struct {
		book             string
		page, start, end int
		quote            string
	}
	ref := map[string]loc{}
	pages := []string{
		"在田野记录中，甲村的成员交换礼物，作者没有说礼物交换一定能形成稳定的社会关系。\n这是一项范围有限的观察。",
		"访谈中有人转述研究者对甲村的看法。原记录并未断言，乙村的互惠关系必然巩固信任。\n本章保留不同居民的解释。",
		"有批评者认为表格会遮蔽地方知识。研究者讨论分类与行政记录，没有把批评者的立场当成自己的结论。"}
	queries := []string{"礼物交换", "互惠关系", "地方知识"}
	for i, body := range pages {
		book := fmt.Sprintf("edition-%d-r1", i)
		text := strings.Repeat(body+"\n", 3)
		pieces := chunker.SplitText(text, chunker.SplitterConfig{ChunkSize: 64, ChunkOverlap: 10, Separators: []string{"。", "\n"}})
		require.Greater(t, len(pieces), 1)
		for j, p := range pieces {
			id := fmt.Sprintf("%s-%d", book, j)
			require.Equal(t, p.Content, string([]rune(text)[p.Start:p.End]))
			ref[id] = loc{book, 18 + i, p.Start, p.End, p.Content}
			info := sqliteTestIndex(id, "stl-case", book, "", true)
			info.Content = p.Content
			saveSQLiteTestVector(t, repo, info, []float32{1, 0})
		}
	}
	for i, q := range queries {
		expected := fmt.Sprintf("edition-%d-r1", i)
		info := sqliteTestIndex("elsewhere"+expected, "separate", "unrelated", "", true)
		info.Content = strings.Repeat(q, 5)
		saveSQLiteTestVector(t, repo, info, []float32{1, 0})
		results, err := repo.Retrieve(context.Background(), types.RetrieveParams{KnowledgeBaseIDs: []string{"stl-case"}, Query: q, TopK: 5, RetrieverType: types.KeywordsRetrieverType})
		require.NoError(t, err)
		require.NotEmpty(t, results)
		require.NotEmpty(t, results[0].Results)
		for _, hit := range results[0].Results {
			require.Contains(t, ref, hit.ChunkID)
		}
		first := ref[results[0].Results[0].ChunkID]
		require.Equal(t, expected, first.book)
		require.Contains(t, first.quote, q)
		t.Logf("query %s -> %s PDF %d chars [%d,%d)", q, first.book, first.page, first.start, first.end)
	}
	require.NoError(t, repo.DeleteByKnowledgeIDList(context.Background(), []string{"edition-0-r1"}, 2, ""))
	// A newer edition may reuse the same text, but must have a different stable locator.
	next := sqliteTestIndex("edition-0-r2-0", "stl-case", "edition-0-r2", "", true)
	next.Content = "修订版仍讨论礼物交换，研究范围仅限甲村。"
	saveSQLiteTestVector(t, repo, next, []float32{0, 1})
	for _, kind := range []types.RetrieverType{types.KeywordsRetrieverType, types.VectorRetrieverType} {
		found, err := repo.Retrieve(context.Background(), types.RetrieveParams{
			KnowledgeBaseIDs: []string{"stl-case"}, KnowledgeIDs: []string{"edition-0-r1", "edition-0-r2"},
			Query: queries[0], Embedding: []float32{0, 1}, TopK: 20, RetrieverType: kind,
		})
		require.NoError(t, err)
		require.Len(t, found, 1)
		require.Len(t, found[0].Results, 1)
		require.Equal(t, next.ChunkID, found[0].Results[0].ChunkID)
	}
	t.Logf("checked %d chunks and replaced a withdrawn edition", len(ref))
}
