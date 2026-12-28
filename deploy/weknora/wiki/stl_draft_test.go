package handler

import (
	"context"
	"encoding/json"
	"strings"
	"testing"

	"github.com/Tencent/WeKnora/internal/types"
)

func TestSTLDraftAttribution(t *testing.T) {
	base := context.Background()
	key := strings.Repeat("a", 64)
	meta, _ := json.Marshal(map[string]string{"origin": "stl_machine_draft", "protocol": "d2-passage-1", "projection": key})
	page := types.WikiPage{Status: "draft", Slug: "stl-d2-auto-" + key[:24], PageMetadata: types.JSON(meta)}
	ctx, ok := stlDraftContext(base, "passage-v1", nil, &page, 0)
	if !ok || stlWikiActivity(ctx, "create") != "pipeline_create" {
		t.Fatal("automatic creation")
	}
	page.LastEditSource, page.Version = types.WikiEditSourcePipeline, 2
	next := page
	next.Content = "new"
	ctx, ok = stlDraftContext(base, "passage-v1", &page, &next, 2)
	saved, has := types.WikiPageWriteSnapshotFromContext(ctx)
	if !ok || !has || !types.WikiPageWriteSnapshotMatches(saved, &page) ||
		types.WikiPageWriteSnapshotMatches(saved, &next) || stlWikiActivity(ctx, "edit") != "pipeline_edit" {
		t.Fatal("changed snapshot or edit source")
	}
	for _, v := range []int{0, 1, 3} {
		if _, ok := stlDraftContext(base, "passage-v1", &page, &next, v); ok {
			t.Fatal("missing or stale version")
		}
	}
	for _, mutate := range []func(*types.WikiPage){
		func(p *types.WikiPage) { p.Status = "published" },
		func(p *types.WikiPage) { p.Slug = "other" },
		func(p *types.WikiPage) { p.PageMetadata = nil },
	} {
		p := next
		mutate(&p)
		if _, ok := stlDraftContext(base, "passage-v1", &page, &p, 2); ok {
			t.Fatal("unexpected draft identity")
		}
	}
	ctx, ok = stlDraftContext(base, "", &page, &next, 2)
	if !ok || stlWikiActivity(ctx, "edit") != "manual_edit" {
		t.Fatal("native edit reclassified")
	}
	for _, src := range []string{"", "user", "agent", "revert"} {
		page.LastEditSource = src
		if _, ok := stlDraftContext(base, "passage-v1", &page, &next, 2); ok {
			t.Fatal("overwrote a non-pipeline version")
		}
	}
}
