# notion-mcp

MCP server that caches Notion blog posts locally with SQLite FTS5 search.

## Setup

```bash
uv run --directory ~/repos/notion-mcp notion-mcp
```

## Claude Code Registration

Add to `~/.claude/settings.json`:

```json
{
  "notion-mcp": {
    "command": "uv",
    "args": ["run", "--directory", "/Users/lefv/repos/notion-mcp", "notion-mcp"],
    "env": {}
  }
}
```

## Tools

| Tool | Description |
|------|-------------|
| `blog_ingest` | Cache a single blog post |
| `blog_ingest_batch` | Cache multiple posts at once |
| `blog_delete` | Remove a post from cache |
| `blog_search` | BM25 full-text search |
| `blog_list` | List posts with optional filters |
| `blog_get` | Get full post content |

## Tests

```bash
cd ~/repos/notion-mcp && uv run pytest tests/
```
