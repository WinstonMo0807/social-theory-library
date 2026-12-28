// Offline preflight for v0.9.1. Build as an overlay under Tencent/WeKnora.
// Feed one public stage projection per JSON line; emit no text or identifiers.
package main

import (
	"bufio"
	"encoding/json"
	"os"
	"strings"
	"unicode/utf8"

	"github.com/Tencent/WeKnora/internal/infrastructure/chunker"
	"github.com/Tencent/WeKnora/internal/infrastructure/docparser"
	secutils "github.com/Tencent/WeKnora/internal/utils"
)

func inspect(source string, cfg chunker.SplitterConfig) string {
	clean := strings.TrimSpace(secutils.CleanMarkdown(source))
	if clean == "" || clean != source {
		return "cleaner_changed_text"
	}
	// The manual path scans Markdown targets and HTML images. A literal
	// exclamation mark next to a bracket is also normal punctuation.
	lower := strings.ToLower(clean)
	if (strings.Contains(clean, "![") && (strings.Contains(clean, "](") ||
		strings.Contains(lower, "http") || strings.Contains(lower, "base64"))) ||
		strings.Contains(lower, "<img") || strings.Contains(lower, "data:image/") ||
		strings.Contains(lower, "resource://") || strings.Contains(lower, "provider://") ||
		docparser.HasUnresolvedInlineImagePayload(clean) || docparser.UnwrapLinkedImages(clean) != clean {
		return "image_resolution_not_tested"
	}
	clean = docparser.NormalizeHTMLTables(chunker.NormalizeLineEndings(clean))
	if clean != source {
		return "normalization_changed_text"
	}
	chunks := chunker.Split(clean, cfg)
	if len(chunks) != 1 {
		return "not_one_chunk"
	}
	if chunks[0].Content != source {
		return "content_mismatch"
	}
	if chunks[0].Start != 0 || chunks[0].End != utf8.RuneCountInString(source) {
		return "offset_mismatch"
	}
	return "verified"
}

func main() {
	cfg := chunker.NormalizeSplitterConfig(chunker.SplitterConfig{ChunkSize: 1024, ChunkOverlap: 0})
	scanner := bufio.NewScanner(os.Stdin)
	result := make(map[string]int)
	for scanner.Scan() {
		var s string
		if json.Unmarshal(scanner.Bytes(), &s) != nil {
			os.Exit(2)
		}
		result[inspect(s, cfg)]++
	}
	if scanner.Err() != nil || len(result) == 0 {
		os.Exit(3)
	}
	if json.NewEncoder(os.Stdout).Encode(result) != nil {
		os.Exit(4)
	}
}
