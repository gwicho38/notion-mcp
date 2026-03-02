"""Tests for the BlogCache."""

import tempfile
from pathlib import Path

import pytest

from notion_mcp.cache import BlogCache


@pytest.fixture
def cache(tmp_path):
    db_path = tmp_path / "test_cache.db"
    c = BlogCache(db_path=db_path)
    yield c
    c.close()


def _sample_post(**overrides):
    defaults = {
        "page_id": "abc-123",
        "title": "Test Blog Post",
        "content_markdown": "# Hello\n\nThis is a test blog post about engineering.",
        "status": "Done",
        "categories": ["engineering", "testing"],
        "publication_date": "2026-01-15",
        "created_by": "Alice",
    }
    defaults.update(overrides)
    return defaults


class TestUpsert:
    def test_insert_new_post(self, cache):
        changed = cache.upsert(**_sample_post())
        assert changed is True
        assert cache.post_count == 1

    def test_upsert_unchanged(self, cache):
        cache.upsert(**_sample_post())
        changed = cache.upsert(**_sample_post())
        assert changed is False

    def test_upsert_changed_content(self, cache):
        cache.upsert(**_sample_post())
        changed = cache.upsert(**_sample_post(content_markdown="# Updated\n\nNew content."))
        assert changed is True
        assert cache.post_count == 1

    def test_upsert_multiple(self, cache):
        cache.upsert(**_sample_post(page_id="p1", title="Post 1"))
        cache.upsert(**_sample_post(page_id="p2", title="Post 2"))
        cache.upsert(**_sample_post(page_id="p3", title="Post 3"))
        assert cache.post_count == 3


class TestDelete:
    def test_delete_existing(self, cache):
        cache.upsert(**_sample_post())
        assert cache.delete("abc-123") is True
        assert cache.post_count == 0

    def test_delete_nonexistent(self, cache):
        assert cache.delete("nonexistent") is False


class TestGet:
    def test_get_existing(self, cache):
        cache.upsert(**_sample_post())
        post = cache.get("abc-123")
        assert post is not None
        assert post["title"] == "Test Blog Post"
        assert post["categories"] == ["engineering", "testing"]
        assert "content_markdown" in post

    def test_get_nonexistent(self, cache):
        assert cache.get("nonexistent") is None


class TestList:
    def test_list_all(self, cache):
        cache.upsert(**_sample_post(page_id="p1", title="Post 1", categories=["engineering"]))
        cache.upsert(**_sample_post(page_id="p2", title="Post 2", categories=["deployment"]))
        posts = cache.list_posts()
        assert len(posts) == 2

    def test_list_filter_category(self, cache):
        cache.upsert(**_sample_post(page_id="p1", categories=["engineering"]))
        cache.upsert(**_sample_post(page_id="p2", categories=["deployment"]))
        posts = cache.list_posts(category="engineering")
        assert len(posts) == 1
        assert posts[0]["page_id"] == "p1"

    def test_list_filter_status(self, cache):
        cache.upsert(**_sample_post(page_id="p1", status="Done"))
        cache.upsert(**_sample_post(page_id="p2", status="In progress"))
        posts = cache.list_posts(status="Done")
        assert len(posts) == 1
        assert posts[0]["page_id"] == "p1"

    def test_list_empty(self, cache):
        posts = cache.list_posts()
        assert posts == []


class TestSearch:
    def test_search_by_title(self, cache):
        cache.upsert(**_sample_post(page_id="p1", title="Kubernetes Deployment Guide"))
        cache.upsert(**_sample_post(page_id="p2", title="React Component Testing"))
        results = cache.search("kubernetes")
        assert len(results) == 1
        assert results[0]["page_id"] == "p1"

    def test_search_by_content(self, cache):
        cache.upsert(**_sample_post(
            page_id="p1",
            content_markdown="We deployed our microservices to production using Docker containers.",
        ))
        cache.upsert(**_sample_post(
            page_id="p2",
            content_markdown="The frontend uses React with TypeScript for type safety.",
        ))
        results = cache.search("docker containers")
        assert len(results) >= 1
        assert results[0]["page_id"] == "p1"

    def test_search_by_category(self, cache):
        cache.upsert(**_sample_post(page_id="p1", categories=["engineering", "r&d"]))
        cache.upsert(**_sample_post(page_id="p2", categories=["deployment"]))
        results = cache.search("engineering")
        assert any(r["page_id"] == "p1" for r in results)

    def test_search_no_results(self, cache):
        cache.upsert(**_sample_post())
        results = cache.search("xyznonexistent")
        assert results == []

    def test_search_has_snippet(self, cache):
        cache.upsert(**_sample_post(
            content_markdown="Docker containers provide isolation. Kubernetes orchestrates containers at scale."
        ))
        results = cache.search("docker")
        assert len(results) == 1
        assert "snippet" in results[0]

    def test_search_has_relevance_score(self, cache):
        cache.upsert(**_sample_post())
        results = cache.search("engineering")
        assert len(results) >= 1
        assert "relevance_score" in results[0]
        assert results[0]["relevance_score"] >= 0

    def test_search_max_results(self, cache):
        for i in range(20):
            cache.upsert(**_sample_post(
                page_id=f"p{i}",
                title=f"Engineering Post {i}",
                content_markdown=f"This engineering post #{i} covers software engineering topics.",
            ))
        results = cache.search("engineering", max_results=5)
        assert len(results) == 5


class TestPersistence:
    def test_survives_reopen(self, tmp_path):
        db_path = tmp_path / "persist.db"

        c1 = BlogCache(db_path=db_path)
        c1.upsert(**_sample_post())
        assert c1.post_count == 1
        c1.close()

        c2 = BlogCache(db_path=db_path)
        assert c2.post_count == 1
        post = c2.get("abc-123")
        assert post is not None
        assert post["title"] == "Test Blog Post"

        results = c2.search("engineering")
        assert len(results) >= 1
        c2.close()
