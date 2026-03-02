"""Notion MCP Server — local cache and search over Notion blog content.

Tools:
    - blog_ingest: Ingest a single blog post into the cache
    - blog_ingest_batch: Ingest multiple blog posts at once
    - blog_delete: Remove a post from cache
    - blog_search: BM25 full-text search across cached posts
    - blog_list: List all cached posts with optional filters
    - blog_get: Get full content of a specific cached post
"""

import json
import logging
import sys
from contextlib import asynccontextmanager
from typing import Optional

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field, ConfigDict

from .cache import BlogCache

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger(__name__)

_cache: Optional[BlogCache] = None


@asynccontextmanager
async def server_lifespan(mcp_server):
    global _cache
    _cache = BlogCache()
    logger.info("Notion MCP ready: %d cached posts", _cache.post_count)
    yield {"cache": _cache}
    if _cache:
        _cache.close()


mcp = FastMCP(
    "notion_mcp",
    lifespan=server_lifespan,
    instructions=(
        "Local cache and search over Notion blog posts from the Lysk Internal Blogs database.\n\n"
        "INGESTION WORKFLOW:\n"
        "1. Use the Notion MCP to fetch blog posts from the Internal Blogs database\n"
        "2. Call blog_ingest or blog_ingest_batch to cache them locally\n"
        "3. Use blog_search, blog_list, blog_get for fast cached access\n\n"
        "SEARCH:\n"
        "- blog_search uses BM25 full-text search with Porter stemming\n"
        "- Search covers title, content, and categories\n"
        "- Results include relevance scores and text snippets\n\n"
        "TOOLS:\n"
        "- blog_ingest / blog_ingest_batch: Write posts to cache (call after reading from Notion MCP)\n"
        "- blog_search: Full-text search across all cached posts\n"
        "- blog_list: List posts, optionally filtered by category or status\n"
        "- blog_get: Retrieve full markdown content of a specific post\n"
        "- blog_delete: Remove a post from cache\n"
    ),
)


# --- Input Models ---


class BlogIngestInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    page_id: str = Field(..., description="Notion page ID", min_length=1)
    title: str = Field(..., description="Blog post title", min_length=1)
    content_markdown: str = Field(..., description="Full markdown content of the blog post")
    status: Optional[str] = Field(default=None, description="Post status (e.g. Done, In progress)")
    categories: Optional[list[str]] = Field(default=None, description="Category tags")
    publication_date: Optional[str] = Field(default=None, description="Publication date (ISO format)")
    created_by: Optional[str] = Field(default=None, description="Author name")
    last_edited: Optional[str] = Field(default=None, description="Last edited timestamp")


class BlogIngestBatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    posts: list[BlogIngestInput] = Field(..., description="List of blog posts to ingest", min_length=1)


class BlogSearchInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    query: str = Field(
        ...,
        description="Search query. Uses BM25 full-text search across title, content, and categories.",
        min_length=1,
        max_length=500,
    )
    max_results: int = Field(default=10, description="Maximum results to return (1-50)", ge=1, le=50)


class BlogListInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    category: Optional[str] = Field(default=None, description="Filter by category (e.g. engineering, deployment)")
    status: Optional[str] = Field(default=None, description="Filter by status (e.g. Done, In progress)")


class BlogGetInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    page_id: str = Field(..., description="Notion page ID of the blog post", min_length=1)


class BlogDeleteInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    page_id: str = Field(..., description="Notion page ID of the post to remove", min_length=1)


# --- Tools ---


@mcp.tool(
    name="blog_ingest",
    annotations={
        "title": "Ingest Blog Post",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def blog_ingest(params: BlogIngestInput) -> str:
    """Ingest a Notion blog post into the local cache.

    Call this after reading a blog post from the Notion MCP. The post content
    is cached locally for fast search and retrieval.
    """
    if _cache is None:
        return json.dumps({"error": "Cache not initialized"})

    changed = _cache.upsert(
        page_id=params.page_id,
        title=params.title,
        content_markdown=params.content_markdown,
        status=params.status,
        categories=params.categories,
        publication_date=params.publication_date,
        created_by=params.created_by,
        last_edited=params.last_edited,
    )

    logger.info("blog_ingest: page_id=%s title=%r changed=%s", params.page_id, params.title, changed)
    return json.dumps({
        "status": "ingested" if changed else "unchanged",
        "page_id": params.page_id,
        "title": params.title,
        "cached_posts": _cache.post_count,
    })


@mcp.tool(
    name="blog_ingest_batch",
    annotations={
        "title": "Batch Ingest Blog Posts",
        "readOnlyHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def blog_ingest_batch(params: BlogIngestBatchInput) -> str:
    """Ingest multiple blog posts at once for bulk sync."""
    if _cache is None:
        return json.dumps({"error": "Cache not initialized"})

    ingested = 0
    unchanged = 0
    for post in params.posts:
        changed = _cache.upsert(
            page_id=post.page_id,
            title=post.title,
            content_markdown=post.content_markdown,
            status=post.status,
            categories=post.categories,
            publication_date=post.publication_date,
            created_by=post.created_by,
            last_edited=post.last_edited,
        )
        if changed:
            ingested += 1
        else:
            unchanged += 1

    logger.info("blog_ingest_batch: %d ingested, %d unchanged", ingested, unchanged)
    return json.dumps({
        "ingested": ingested,
        "unchanged": unchanged,
        "total_posts": len(params.posts),
        "cached_posts": _cache.post_count,
    })


@mcp.tool(
    name="blog_delete",
    annotations={
        "title": "Delete Cached Post",
        "readOnlyHint": False,
        "destructiveHint": True,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def blog_delete(params: BlogDeleteInput) -> str:
    """Remove a blog post from the local cache."""
    if _cache is None:
        return json.dumps({"error": "Cache not initialized"})

    existed = _cache.delete(params.page_id)
    logger.info("blog_delete: page_id=%s existed=%s", params.page_id, existed)
    return json.dumps({
        "status": "deleted" if existed else "not_found",
        "page_id": params.page_id,
        "cached_posts": _cache.post_count,
    })


@mcp.tool(
    name="blog_search",
    annotations={
        "title": "Search Blog Posts",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def blog_search(params: BlogSearchInput) -> str:
    """BM25 full-text search across cached blog posts.

    Searches title, content, and categories. Returns ranked results
    with relevance scores and text snippets.
    """
    if _cache is None:
        return json.dumps({"error": "Cache not initialized"})

    results = _cache.search(params.query, max_results=params.max_results)

    if not results:
        return json.dumps({
            "query": params.query,
            "results": [],
            "message": "No matching posts found. Try different search terms or check blog_list.",
        })

    # Strip full content from search results to keep response compact
    for r in results:
        r.pop("content_markdown", None)

    logger.info("blog_search: query=%r results=%d", params.query, len(results))
    return json.dumps({
        "query": params.query,
        "result_count": len(results),
        "results": results,
    }, indent=2, default=str)


@mcp.tool(
    name="blog_list",
    annotations={
        "title": "List Blog Posts",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def blog_list(params: BlogListInput) -> str:
    """List all cached blog posts, optionally filtered by category or status."""
    if _cache is None:
        return json.dumps({"error": "Cache not initialized"})

    posts = _cache.list_posts(category=params.category, status=params.status)

    # Return metadata only (no full content)
    summaries = []
    for p in posts:
        summaries.append({
            "page_id": p["page_id"],
            "title": p["title"],
            "status": p.get("status"),
            "categories": p.get("categories", []),
            "publication_date": p.get("publication_date"),
            "created_by": p.get("created_by"),
        })

    logger.info("blog_list: category=%r status=%r count=%d", params.category, params.status, len(summaries))
    return json.dumps({
        "post_count": len(summaries),
        "filters": {"category": params.category, "status": params.status},
        "posts": summaries,
    }, indent=2, default=str)


@mcp.tool(
    name="blog_get",
    annotations={
        "title": "Get Blog Post",
        "readOnlyHint": True,
        "destructiveHint": False,
        "idempotentHint": True,
        "openWorldHint": False,
    },
)
async def blog_get(params: BlogGetInput) -> str:
    """Get the full markdown content of a specific cached blog post."""
    if _cache is None:
        return json.dumps({"error": "Cache not initialized"})

    post = _cache.get(params.page_id)
    if not post:
        return json.dumps({
            "error": f"Post not found: {params.page_id}",
            "cached_posts": _cache.post_count,
        })

    logger.info("blog_get: page_id=%s title=%r", params.page_id, post.get("title"))
    return json.dumps(post, indent=2, default=str)


def main():
    mcp.run()


if __name__ == "__main__":
    main()
