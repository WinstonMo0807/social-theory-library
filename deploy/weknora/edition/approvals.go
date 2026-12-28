package service

import (
	"encoding/hex"
	"encoding/json"
	"sync"
)

// Always loaded from the reviewed private build. The request cannot change
// the allowed edition, its access class, target KB, data, vector or order.
var stlApprovals = sync.OnceValues(func() (map[string]*stlSeal, bool) {
	return stlCheckApprovals([]byte(stlEditionSeal))
})

func stlCheckApprovals(raw []byte) (map[string]*stlSeal, bool) {
	var envelope struct{ Documents []*stlSeal }
	if json.Unmarshal(raw, &envelope) != nil {
		return nil, false
	}
	books := envelope.Documents
	if books == nil {
		var pilot stlSeal
		if json.Unmarshal(raw, &pilot) != nil || pilot.Access != "" || pilot.Count != 628 {
			return nil, false
		}
		pilot.Access = "public"
		books = []*stlSeal{&pilot}
	} else if len(books) != 57 {
		return nil, false
	}
	result := map[string]*stlSeal{}
	destinations := map[string]string{}
	names := map[string]bool{}
	counts := map[string]int{}
	windows := map[string]int{}
	for _, s := range books {
		if s == nil || s.Binding.KB == "" || s.Binding.Name == "" || s.Binding.Embedding == "" ||
			(s.Access != "public" && s.Access != "registered") || s.Count <= 0 || s.Count > 17000 ||
			len(s.Hashes) != (s.Count+31)/32+1 || names[s.Document] {
			return nil, false
		}
		if h, e := hex.DecodeString(s.Document); e != nil || len(h) != 32 {
			return nil, false
		}
		if id := destinations[s.Access]; id != "" && id != s.Binding.KB {
			return nil, false
		}
		destinations[s.Access] = s.Binding.KB
		names[s.Document] = true
		counts[s.Access]++
		windows[s.Access] += s.Count
		for _, k := range s.Hashes {
			if hash, err := hex.DecodeString(k); err != nil || len(hash) != 32 || result[k] != nil {
				return nil, false
			}
			result[k] = s
		}
	}
	if len(books) > 1 && (counts["public"] != 10 || counts["registered"] != 47 || windows["public"] != 43080 ||
		windows["registered"] != 106854 || destinations["public"] == destinations["registered"]) {
		return nil, false
	}
	return result, true
}
