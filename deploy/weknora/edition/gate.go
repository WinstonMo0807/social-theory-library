// Scoped to one call of the isolated importer. Regular retrieval and writes
// have no marker and keep their original behavior.
package types

import (
	"context"
	"sync/atomic"
)

type STLIndexCheck struct {
	KnowledgeID, KBID string
	Chunks            map[string]*Chunk
	Vectors           map[string][]float32
	ReadOnly          bool
	Count             atomic.Int32
}
type stlIndexKey struct{}

func WithSTLIndex(ctx context.Context, check *STLIndexCheck) context.Context {
	return context.WithValue(ctx, stlIndexKey{}, check)
}
func STLIndex(ctx context.Context) *STLIndexCheck {
	v, _ := ctx.Value(stlIndexKey{}).(*STLIndexCheck)
	return v
}

type STLRequest struct {
	Source  STLEdition
	Title   string
	Entries []STLEntry
	Vectors [][]float32
	Commit  bool
}

type STLReceipt struct {
	Document               string
	Knowledge              string
	Start, Count, Verified int
	Ready                  bool
}
type STLStage string

func (s STLStage) Error() string { return string(s) }
