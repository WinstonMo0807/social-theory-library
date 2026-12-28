// Optional Standard build overlay. Identity stays with the authenticated
// operator. Only the edit source of explicitly marked STL drafts changes.
package handler

import (
	"context"
	"encoding/hex"
	"encoding/json"

	"github.com/Tencent/WeKnora/internal/types"
)

const stlDraftHeader = "X-STL-Wiki-Projection"

// A marker is provenance, never an access grant. Both operations go through
// the original router, KB checks, write service and audit log.
func stlDraftContext(ctx context.Context, marker string, previous, page *types.WikiPage, version int) (context.Context, bool) {
	if marker == "" {
		return types.WithWikiEditSource(ctx, types.WikiEditSourceUser), true
	}
	if marker != "passage-v1" || page.Status != types.WikiPageStatusDraft {
		return ctx, false
	}
	var meta struct {
		Origin     string `json:"origin"`
		Protocol   string `json:"protocol"`
		Projection string `json:"projection"`
	}
	if json.Unmarshal(page.PageMetadata, &meta) != nil || meta.Origin != "stl_machine_draft" ||
		meta.Protocol != "d2-passage-1" || len(meta.Projection) != 64 ||
		page.Slug != "stl-d2-auto-"+meta.Projection[:24] {
		return ctx, false
	}
	if _, err := hex.DecodeString(meta.Projection); err != nil {
		return ctx, false
	}
	if previous != nil {
		if version < 1 || previous.Version != version || previous.Status != types.WikiPageStatusDraft ||
			previous.Slug != page.Slug || previous.LastEditSource != types.WikiEditSourcePipeline {
			return ctx, false
		}
		ctx = types.WithWikiPageWriteSnapshot(ctx, previous)
	}
	return types.WithWikiEditSource(ctx, types.WikiEditSourcePipeline), true
}

func stlWikiActivity(ctx context.Context, op string) string {
	if types.WikiEditSourceFromContext(ctx) == types.WikiEditSourcePipeline {
		return "pipeline_" + op
	}
	return "manual_" + op
}
