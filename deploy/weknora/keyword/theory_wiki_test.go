package repository

// This non-serving repository contract runs only against a new private test DB.
// No route, token, tenant account or online knowledge base is involved.
import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"testing"

	"github.com/Tencent/WeKnora/internal/types"
	"gorm.io/driver/sqlite"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
)

func TestSTLTheoryDraftHistory(t *testing.T) {
	if os.Getenv("STL_PRIVATE_WIKI") != "test" {
		t.Skip("local contract")
	}
	check := func(ok bool, what string) {
		t.Helper()
		if !ok {
			t.Fatal(what)
		}
	}
	var pages []types.WikiPage
	check(json.NewDecoder(os.Stdin).Decode(&pages) == nil && len(pages) > 0, "payload")
	name := "wiki-contract.sqlite3"
	f, e := os.OpenFile(name, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	check(e == nil, "requires new file")
	f.Close()
	db, e := gorm.Open(sqlite.Open(name), &gorm.Config{Logger: logger.Default.LogMode(logger.Silent)})
	check(e == nil, "database")
	raw, e := db.DB()
	check(e == nil, "handle")
	defer raw.Close()
	raw.SetMaxOpenConns(1)
	check(db.AutoMigrate(&types.WikiPage{}, &types.WikiPageRevision{}) == nil, "schema")
	var table string
	var stmt = gorm.Statement{DB: db}
	e = stmt.Parse(&types.KnowledgeBase{})
	check(e == nil, "kb schema")
	table = stmt.Schema.Table
	check(db.Exec("CREATE TABLE "+table+" (id TEXT PRIMARY KEY, tenant_id INTEGER, deleted_at DATETIME)").Error == nil, "fixture")
	check(db.Exec("INSERT INTO "+table+" (id,tenant_id) VALUES (?,?)", "stl-draft-only", 1).Error == nil, "kb")
	repo := NewWikiPageRepository(db)
	ctx := context.Background()
	for i, page := range pages {
		check(page.Status == types.WikiPageStatusDraft && types.IsValidWikiPageType(page.PageType) && page.Version == 1 && page.ID != "" && len(page.ChunkRefs) > 0 && len(page.PageMetadata) > 0, "draft")
		page.KnowledgeBaseID = "stl-draft-only"
		page.TenantID = 1
		check(repo.Create(ctx, &page) == nil, "create")
		got, err := repo.GetBySlug(ctx, page.KnowledgeBaseID, page.Slug)
		check(err == nil && got.ID == page.ID && got.Content == page.Content && got.Status == "draft" && len(got.ChunkRefs) == len(page.ChunkRefs), "roundtrip")
		previous := *got
		rev := &types.WikiPageRevision{ID: fmt.Sprintf("r-%d", i), PageID: got.ID, TenantID: 1, KnowledgeBaseID: got.KnowledgeBaseID, Version: 1, Slug: got.Slug, Title: got.Title, Content: got.Content, PageType: got.PageType, Status: got.Status}
		got.Status = types.WikiPageStatusArchived
		check(repo.UpdateWithRevision(ctx, got, rev) == nil && got.Version == 2, "archive")
		check(errors.Is(repo.Update(ctx, &previous), ErrWikiPageConflict) && previous.Version == 1, "stale write")
		snap, err := repo.GetRevision(ctx, got.KnowledgeBaseID, got.ID, 1)
		check(err == nil && snap.Content == page.Content && snap.Status == "draft", "history")
		rev.ID = fmt.Sprintf("a-%d", i)
		rev.Version = 2
		rev.Status = "archived"
		got.Status = types.WikiPageStatusDraft
		check(repo.UpdateWithRevision(ctx, got, rev) == nil && got.Version == 3, "restore")
		final, e := repo.GetByID(ctx, page.ID)
		check(e == nil && final.Status == "draft" && final.Version == 3 && final.Content == page.Content, "verify")
	}
	fmt.Printf("drafts=%d history=%d stale_rejected=%d restored=%d\n", len(pages), 2*len(pages), len(pages), len(pages))
}
