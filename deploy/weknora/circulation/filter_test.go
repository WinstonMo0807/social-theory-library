package service

import (
	"encoding/json"
	"github.com/Tencent/WeKnora/internal/types"
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"time"
)

func TestSTLCirculation(t *testing.T) {
	oldHead, oldDocs := stlHead, stlDocuments
	defer func() { stlHead = oldHead; stlDocuments = oldDocs }()
	stlHead = filepath.Join(t.TempDir(), "projection")
	stlDocuments = map[string]string{"a": "one", "b": "one", "c": "two"}
	write := func(body []byte) {
		t.Helper()
		if err := os.WriteFile(stlHead, body, 0600); err != nil {
			t.Fatal(err)
		}
	}
	save := func(v stlView) { body, _ := json.Marshal(v); write(body) }
	now := time.Now().UnixNano()
	view := stlView{stlShelf, now, now + int64(time.Minute), []string{"b", "c"}}
	other := types.SearchParams{KnowledgeIDs: []string{"x"}}
	if f, e := stlRestrict("unrelated", &other); f != nil || e != nil || other.KnowledgeIDs[0] != "x" {
		t.Fatal("unrelated")
	}
	invalid := func() {
		if _, e := stlRestrict("one", &types.SearchParams{}); e == nil {
			t.Fatal("stale snapshot accepted")
		}
	}
	invalid()
	for _, v := range []stlView{
		{"other", view.Epoch, view.Expires, []string{}},
		{stlShelf, view.Epoch, view.Expires, []string{"b", "b"}},
		{stlShelf, view.Epoch, view.Expires, []string{"unknown"}},
		{stlShelf, view.Epoch, view.Expires, nil},
		{stlShelf, view.Epoch - 5, view.Epoch, []string{"a"}},
		{stlShelf, view.Epoch, view.Expires + int64(time.Minute), []string{"a"}},
	} {
		save(v)
		invalid()
	}
	write([]byte("not a snapshot"))
	invalid()
	valid, _ := json.Marshal(view)
	write(append(valid, valid...))
	invalid()
	save(view)
	mixed := types.SearchParams{KnowledgeBaseIDs: []string{"one", "other"}}
	if _, e := stlRestrict("one", &mixed); e == nil {
		t.Fatal("mixed scopes")
	}
	for _, pair := range []struct{ in, out []string }{
		{nil, []string{"b"}}, {[]string{"a"}, []string{}}, {[]string{"a", "b", "c"}, []string{"b"}},
	} {
		p := types.SearchParams{KnowledgeIDs: pair.in}
		f, e := stlRestrict("one", &p)
		if e != nil || !reflect.DeepEqual(p.KnowledgeIDs, pair.out) || f.empty() != (len(pair.out) == 0) {
			t.Fatal("filter")
		}
	}
	p := types.SearchParams{KnowledgeBaseIDs: []string{"one", "two"}}
	gate, e := stlRestrict("one", &p)
	if e != nil || !reflect.DeepEqual(p.KnowledgeIDs, view.Active) {
		t.Fatal("two scopes")
	}
	res := []*types.SearchResult{{KnowledgeID: "b", KnowledgeBaseID: "one"}}
	if gate.verify(res) != nil {
		t.Fatal("active")
	}
	res[0].CitationSources = []*types.SearchResult{{KnowledgeID: "a", KnowledgeBaseID: "one"}}
	if gate.verify(res) == nil {
		t.Fatal("retired citation")
	}
	res[0].CitationSources = nil
	res[0].ContentRevision = 1
	if gate.verify(res) == nil {
		t.Fatal("edited content")
	}
	res[0].ContentRevision = 0
	view.Epoch++
	save(view)
	if gate.verify(res) == nil {
		t.Fatal("racing update")
	}
	view.Active = []string{}
	save(view)
	if rows, err := (*knowledgeBaseService)(nil).HybridSearch(nil, "one", types.SearchParams{}); err != nil || len(rows) > 0 {
		t.Fatal("empty gate")
	}
	if out, err := (*knowledgeBaseService)(nil).HybridSearchWithRerank(nil, "one", types.SearchParams{}); err != nil || out == nil || len(out.Results) > 0 {
		t.Fatal("empty rerank")
	}
}
