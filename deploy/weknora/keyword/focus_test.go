package qdrant

import (
	"context"
	"errors"
	q "github.com/qdrant/go-client/qdrant"
	"google.golang.org/protobuf/proto"
	"testing"
)

func TestSTLFocus(t *testing.T) {
	f := &q.Filter{Must: []*q.Condition{q.NewMatchKeyword("edition", "A")}, MustNot: []*q.Condition{q.NewMatchKeyword("chunk", "out")}}
	for _, s := range []string{"社会", "理论", "比较", "研究"} {
		f.Should = append(f.Should, q.NewMatchText(fieldContent, s))
	}
	req := &q.ScrollPoints{CollectionName: "isolated", Filter: f, Limit: proto.Uint32(2)}
	orig := proto.Clone(req)
	calls := 0
	scroll := func(ctx context.Context, r *q.ScrollPoints) ([]*q.RetrievedPoint, error) {
		calls++
		if !proto.Equal(r.Filter.Must[0], f.Must[0]) || !proto.Equal(r.Filter.MustNot[0], f.MustNot[0]) || len(r.Filter.Should) != 4 || r.GetLimit() != 2 || r.CollectionName != "isolated" {
			t.Fatal("scope")
		}
		if calls == 2 && len(r.Filter.Must) != 2 {
			t.Fatal("text")
		}
		if calls == 3 {
			group := r.Filter.Must[1].GetFilter().Should
			if r.Filter.MinShould != nil || len(group) != 2 || len(group[0].GetFilter().Must) != 3 || len(group[1].GetFilter().Must) != 3 {
				t.Fatal("bounded alternatives")
			}
		}
		if _, ok := ctx.Deadline(); calls > 1 && !ok {
			t.Fatal("missing timeout")
		}
		return []*q.RetrievedPoint{{Id: q.NewIDNum(1)}, {Id: q.NewIDNum(uint64(calls + 1))}}, nil
	}
	rows, err := collectFocused(context.Background(), scroll, req, "研究", true)
	if err != nil || len(rows) != 4 || calls != 3 || !proto.Equal(req, orig) {
		t.Fatal("merge")
	}
	calls = 0
	rows, err = collectFocused(context.Background(), scroll, req, "研究", false)
	if err != nil || len(rows) != 2 || calls != 1 {
		t.Fatal("disabled")
	}
	req.Limit = proto.Uint32(3)
	calls = 0
	_, _ = collectFocused(context.Background(), func(_ context.Context, _ *q.ScrollPoints) ([]*q.RetrievedPoint, error) { calls++; return nil, nil }, req, "研究", true)
	if calls != 1 {
		t.Fatal("undersupplied")
	}
	req.Limit = proto.Uint32(1)
	calls = 0
	rows, err = collectFocused(context.Background(), func(_ context.Context, _ *q.ScrollPoints) ([]*q.RetrievedPoint, error) {
		calls++
		if calls > 1 {
			return nil, errors.New("partial")
		}
		return []*q.RetrievedPoint{{Id: q.NewIDNum(1)}}, nil
	}, req, "研究", true)
	if err == nil || len(rows) > 0 {
		t.Fatal("silent error")
	}
}
