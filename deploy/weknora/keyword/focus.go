// Optional source overlay on top of the v0.9.1 keyword patch. No new index.
// The probe executable can enable it without touching an installed server.
package qdrant

import (
	"context"
	"time"

	"github.com/qdrant/go-client/qdrant"
	"google.golang.org/protobuf/proto"
)

var stlFocus string

func focusFilters(broad *qdrant.Filter, text string) []*qdrant.Filter {
	// Use only intersections of the original filter. Keep excluded ids, tags,
	// scope, enabled status and the OR terms on every pass.
	if len(broad.Should) < 2 || broad.MinShould != nil || text == "" {
		return nil
	}
	phrase := proto.Clone(broad).(*qdrant.Filter)
	// Text matching follows the database tokenizer. Literal equality is
	// checked by stlRank and by STL against the revision, never inferred here.
	phrase.Must = append(phrase.Must, qdrant.NewMatchText(fieldContent, text))
	// A general k-of-n expression exceeded the trial deadline. Limit this
	// approximation to at most three fixed conjunctions. They cannot expand
	// the authorized set. Long queries cost linear space in the token count.
	subset := proto.Clone(broad).(*qdrant.Filter)
	n := len(subset.Should)
	width := n/2 + 1
	last := n - width
	alternatives := &qdrant.Filter{}
	prev := -1
	for _, offset := range []int{0, last / 2, last} {
		if offset == prev {
			continue
		}
		prev = offset
		group := &qdrant.Filter{Must: subset.Should[offset : offset+width]}
		alternatives.Should = append(alternatives.Should, qdrant.NewFilterAsCondition(group))
	}
	subset.Must = append(subset.Must, qdrant.NewFilterAsCondition(alternatives))
	return []*qdrant.Filter{phrase, subset}
}

type pointScroll func(context.Context, *qdrant.ScrollPoints) ([]*qdrant.RetrievedPoint, error)

func collectFocused(ctx context.Context, scroll pointScroll, request *qdrant.ScrollPoints, text string, enabled bool) ([]*qdrant.RetrievedPoint, error) {
	rows, err := scroll(ctx, request)
	if err != nil || !enabled || request.Limit == nil || len(rows) < int(*request.Limit) || request.Filter == nil {
		return rows, err
	}
	seen := make(map[string]bool, len(rows))
	for _, row := range rows {
		seen[row.Id.String()] = true
	}
	bounded, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	for _, filter := range focusFilters(request.Filter, text) {
		probe := proto.Clone(request).(*qdrant.ScrollPoints)
		probe.Filter = filter
		more, err := scroll(bounded, probe)
		if err != nil {
			return nil, err
		}
		for _, row := range more {
			id := row.Id.String()
			if !seen[id] {
				rows = append(rows, row)
				seen[id] = true
			}
		}
	}
	return rows, nil
}
