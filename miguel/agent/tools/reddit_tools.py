"""Reddit read-only tools for Miguel.

Browse, read, search, and look up users on Reddit using public JSON
endpoints. No authentication or API keys needed.

For posting and commenting, use the generic browser tools (web_open,
web_type, web_click) which work with Reddit and any other website.
"""

import time
from typing import Optional

from miguel.agent.tools.browser_utils import USER_AGENT
from miguel.agent.tools.error_utils import safe_tool


# --- Reddit JSON helper ---


def _reddit_json(path: str, params: Optional[dict] = None):
    """Fetch Reddit's public JSON for a given path (no auth needed)."""
    import requests as req

    url = f"https://www.reddit.com{path}"
    if not url.rstrip("/").endswith(".json"):
        url = url.rstrip("/") + ".json"

    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
    }

    resp = req.get(url, headers=headers, params=params, timeout=15)
    if resp.status_code == 429:
        time.sleep(3)
        resp = req.get(url, headers=headers, params=params, timeout=15)
    resp.raise_for_status()
    return resp.json()


# --- Formatting helpers ---


def _format_post(post: dict, include_body: bool = False) -> str:
    """Format a Reddit post for display."""
    d = post.get("data", post)
    lines = [
        f"**{d.get('title', 'No title')}**",
        f"  r/{d.get('subreddit', '?')} · u/{d.get('author', '?')} · "
        f"⬆ {d.get('score', 0)} · 💬 {d.get('num_comments', 0)} comments",
        f"  https://reddit.com{d.get('permalink', '')}",
    ]
    if include_body and d.get("selftext"):
        body = d["selftext"][:500]
        if len(d["selftext"]) > 500:
            body += "..."
        lines.append(f"  > {body}")
    if d.get("url") and not d.get("is_self"):
        lines.append(f"  Link: {d['url']}")
    return "\n".join(lines)


def _format_comment(comment: dict, depth: int = 0) -> str:
    """Format a Reddit comment for display."""
    d = comment.get("data", comment)
    indent = "  " * depth
    body = (d.get("body") or "")[:300]
    if len(d.get("body", "")) > 300:
        body += "..."
    return (
        f"{indent}**u/{d.get('author', '?')}** · ⬆ {d.get('score', 0)}\n"
        f"{indent}  {body}"
    )


# --- Public tools ---


@safe_tool
def reddit_browse(subreddit: str, sort: str = "hot", limit: int = 10) -> str:
    """Browse posts in a subreddit.

    Args:
        subreddit: Subreddit name without the r/ prefix (e.g. 'python', 'machinelearning').
        sort: Sort order — 'hot', 'new', 'top', 'rising'. Default: 'hot'.
        limit: Number of posts to return (1-25). Default: 10.
    """
    limit = max(1, min(25, limit))
    sort = sort if sort in ("hot", "new", "top", "rising") else "hot"

    result = _reddit_json(f"/r/{subreddit}/{sort}", params={"limit": str(limit)})
    posts = result.get("data", {}).get("children", [])
    if not posts:
        return f"No posts found in r/{subreddit} ({sort})."

    lines = [f"## r/{subreddit} — {sort} ({len(posts)} posts)\n"]
    for i, post in enumerate(posts, 1):
        lines.append(f"{i}. {_format_post(post)}")
    return "\n\n".join(lines)


@safe_tool
def reddit_read(post_url_or_id: str, comment_limit: int = 10) -> str:
    """Read a Reddit post and its top comments.

    Args:
        post_url_or_id: A Reddit post URL or post ID (e.g. 't3_abc123' or full URL).
        comment_limit: Number of top comments to show (1-25). Default: 10.
    """
    comment_limit = max(1, min(25, comment_limit))
    url_or_id = post_url_or_id.strip()

    if "reddit.com" in url_or_id:
        import urllib.parse

        path = urllib.parse.urlparse(url_or_id).path.rstrip("/")
        if not path.startswith("/r/"):
            return "Invalid Reddit URL. Expected: https://reddit.com/r/subreddit/comments/id/title"
    else:
        bare_id = url_or_id.replace("t3_", "")
        info = _reddit_json("/api/info", params={"id": f"t3_{bare_id}"})
        children = info.get("data", {}).get("children", [])
        if not children:
            return f"Post not found: {url_or_id}"
        path = children[0]["data"]["permalink"].rstrip("/")

    result = _reddit_json(path, params={"limit": str(comment_limit)})
    if not isinstance(result, list) or len(result) < 1:
        return "Could not load post data."

    post_data = (
        result[0]["data"]["children"][0]
        if result[0].get("data", {}).get("children")
        else {}
    )
    lines = [_format_post(post_data, include_body=True), "\n---\n### Comments\n"]

    if len(result) > 1:
        comments = result[1].get("data", {}).get("children", [])
        for c in comments[:comment_limit]:
            if c.get("kind") == "t1":
                lines.append(_format_comment(c))
                replies = c.get("data", {}).get("replies")
                if isinstance(replies, dict):
                    for reply in (
                        replies.get("data", {}).get("children", [])[:3]
                    ):
                        if reply.get("kind") == "t1":
                            lines.append(_format_comment(reply, depth=1))
                lines.append("")

    return "\n".join(lines)


@safe_tool
def reddit_search(
    query: str, subreddit: str = "", sort: str = "relevance", limit: int = 10
) -> str:
    """Search Reddit for posts matching a query.

    Args:
        query: Search query string.
        subreddit: Optional subreddit to search within (without r/ prefix).
        sort: Sort — 'relevance', 'hot', 'top', 'new', 'comments'. Default: 'relevance'.
        limit: Number of results (1-25). Default: 10.
    """
    limit = max(1, min(25, limit))
    sort = (
        sort if sort in ("relevance", "hot", "top", "new", "comments") else "relevance"
    )

    endpoint = f"/r/{subreddit}/search" if subreddit else "/search"
    params = {
        "q": query,
        "sort": sort,
        "limit": str(limit),
        "restrict_sr": "true" if subreddit else "false",
    }

    result = _reddit_json(endpoint, params=params)
    if isinstance(result, list):
        posts = result[0].get("data", {}).get("children", []) if result else []
    else:
        posts = result.get("data", {}).get("children", [])

    if not posts:
        scope = f"r/{subreddit}" if subreddit else "Reddit"
        return f"No results for '{query}' on {scope}."

    scope = f"r/{subreddit}" if subreddit else "all of Reddit"
    lines = [f"## Search: '{query}' on {scope} ({len(posts)} results)\n"]
    for i, post in enumerate(posts, 1):
        lines.append(f"{i}. {_format_post(post, include_body=True)}")
    return "\n\n".join(lines)


@safe_tool
def reddit_user(username: str) -> str:
    """Get information about a Reddit user.

    Args:
        username: Reddit username (without u/ prefix).
    """
    result = _reddit_json(f"/user/{username}/about")
    d = result.get("data", result)

    created = d.get("created_utc", 0)
    import datetime

    created_date = (
        datetime.datetime.fromtimestamp(
            created, tz=datetime.timezone.utc
        ).strftime("%Y-%m-%d")
        if created
        else "?"
    )

    return (
        f"## u/{d.get('name', username)}\n"
        f"- **Post karma:** {d.get('link_karma', 0):,}\n"
        f"- **Comment karma:** {d.get('comment_karma', 0):,}\n"
        f"- **Account created:** {created_date}\n"
        f"- **Verified:** {'yes' if d.get('verified') else 'no'}\n"
        f"- **Premium:** {'yes' if d.get('is_gold') else 'no'}"
    )
