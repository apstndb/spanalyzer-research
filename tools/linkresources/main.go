// Command linkresources reads a batch of Markdown headers as JSON strings.
// Decode YAML before Markdown processing can turn punctuation in a path
// into emphasis. No filesystem access or link resolution is needed here.
package main

import (
	"encoding/json"
	"fmt"
	"os"
	"sort"

	"github.com/goccy/go-yaml"
)

func collect(node any, resources *[]string) {
	switch v := node.(type) {
	case map[string]any:
		for name, value := range v {
			if name == "resource" {
				// A non-string is an invalid target, just like an empty string.
				target, _ := value.(string)
				*resources = append(*resources, target)
			} else {
				collect(value, resources)
			}
		}
	case []any:
		for _, entry := range v {
			collect(entry, resources)
		}
	}
}

func run() error {
	var headers map[string]string
	if err := json.NewDecoder(os.Stdin).Decode(&headers); err != nil {
		return err
	}
	results := make(map[string][]string)
	for name, header := range headers {
		var node any
		if err := yaml.Unmarshal([]byte(header), &node); err != nil {
			return fmt.Errorf("%s: %w", name, err)
		}
		links := []string{}
		collect(node, &links)
		sort.Strings(links)
		results[name] = links
	}
	return json.NewEncoder(os.Stdout).Encode(results)
}

func main() {
	if err := run(); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
