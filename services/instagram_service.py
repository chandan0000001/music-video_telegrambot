"""
Instagram Media Downloader Service
Extracts high-definition Reels, Single Videos, Photos, and Multi-Item Carousels
from public Instagram posts with multi-layer fallback (Public APIs + yt-dlp).
"""
import os
import re
import uuid
import shutil
import time
import logging
import asyncio
from pathlib import Path
from typing import Dict, Any, List, Tuple, Optional
import aiohttp
import yt_dlp

from config import (
    TEMP_DIR,
    get_instagram_cookie_file,
    INSTAGRAM_SESSION_ID,
    YTDLP_PROXY,
    MAX_UPLOAD_SIZE_BYTES,
    MAX_CAROUSEL_ITEMS,
    MAX_CAROUSEL_TOTAL_BYTES,
    CAROUSEL_CONCURRENCY,
)
from utils.http_client import http_client, stream_url_to_file, download_carousel_batch
from utils.metrics import metrics
from utils.validators import (
    extract_instagram_info,
    is_valid_instagram_url,
    classify_media_restriction
)

logger = logging.getLogger(__name__)


class InstagramService:
    """Service for extracting and downloading media and profiles from Instagram."""

    def __init__(self, temp_base: Optional[Path] = None):
        self.temp_base = temp_base or (TEMP_DIR / "instagram")
        self.temp_base.mkdir(parents=True, exist_ok=True)
        self.max_items_limit = MAX_CAROUSEL_ITEMS
        self.max_total_bytes = MAX_CAROUSEL_TOTAL_BYTES
        self.concurrency = CAROUSEL_CONCURRENCY
        self._media_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._cache_ttl_seconds = 180.0
        self._cache_max_entries = 64

    def _get_cached_media(self, key: str) -> Optional[List[Dict[str, Any]]]:
        """Return non-expired cached media list or purge stale entries."""
        entry = self._media_cache.get(key)
        if not entry:
            return None
        cached_at, items = entry
        if (time.monotonic() - cached_at) > self._cache_ttl_seconds:
            self._media_cache.pop(key, None)
            return None
        return [dict(item) for item in items]

    def _set_cached_media(self, key: str, items: List[Dict[str, Any]]) -> None:
        """Store media list in bounded TTL cache."""
        now = time.monotonic()
        expired = [k for k, (ts, _) in self._media_cache.items() if (now - ts) > self._cache_ttl_seconds]
        for k in expired:
            self._media_cache.pop(k, None)
        while len(self._media_cache) >= self._cache_max_entries:
            oldest_key = next(iter(self._media_cache))
            self._media_cache.pop(oldest_key, None)
        self._media_cache[key] = (now, [dict(item) for item in items])

    def _get_job_dir(self) -> Path:
        """Create a dedicated temporary directory for a download job."""
        from utils.disk_cleaner import register_active_job_dir

        job_id = uuid.uuid4().hex[:12]
        job_dir = self.temp_base / f"job_{job_id}"
        job_dir.mkdir(parents=True, exist_ok=True)
        register_active_job_dir(job_dir)
        return job_dir

    def cleanup_job_dir(self, job_dir: Path) -> None:
        """Safely remove temporary job directory."""
        from utils.disk_cleaner import unregister_active_job_dir

        unregister_active_job_dir(job_dir)
        try:
            if job_dir.exists() and job_dir.is_dir():
                shutil.rmtree(job_dir, ignore_errors=True)
                logger.debug(f"Cleaned up Instagram temp dir: {job_dir}")
        except Exception as e:
            logger.warning(f"Failed to remove Instagram temp dir {job_dir}: {e}")

    async def get_instagram_profile(self, username_or_url: str) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
        """
        Fetch public profile info and original HD DP (Profile Picture) for any Instagram account.
        Works for both Public and Private accounts.
        Returns: (success, profile_data_dict, error_message)
        """
        clean_user = username_or_url.strip().lstrip("@")
        if "instagram.com" in clean_user:
            parsed_info = extract_instagram_info(username_or_url)
            if parsed_info and parsed_info[0] == "profile":
                clean_user = parsed_info[1]
            else:
                clean_user = clean_user.rstrip("/").split("/")[-1]
        clean_user = clean_user.strip("/").strip()

        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.]{0,29}", clean_user) or ".." in clean_user:
            return False, None, "⚠️ Invalid username provided."

        # Strategy 1: Instagram Official Web Client API (web_profile_info)
        try:
            profile = await self._fetch_profile_via_api(clean_user)
            if profile:
                return True, profile, None
        except Exception as e:
            logger.debug(f"Instagram web_profile_info failed for @{clean_user}: {e}")

        # Strategy 2: Web Scraping / OpenGraph meta tags fallback
        try:
            profile = await self._fetch_profile_via_web(clean_user)
            if profile:
                return True, profile, None
        except Exception as e:
            logger.debug(f"Instagram web scraping failed for @{clean_user}: {e}")

        # Strategy 3: yt-dlp native extraction fallback
        try:
            profile = await self._fetch_profile_via_ytdlp(clean_user)
            if profile:
                return True, profile, None
        except Exception as e:
            logger.debug(f"yt-dlp profile extraction failed for @{clean_user}: {e}")

        return False, None, f"⚠️ Could not find Instagram profile for <code>@{clean_user}</code>. The account may not exist or is restricted."

    async def _fetch_profile_via_api(self, username: str) -> Optional[Dict[str, Any]]:
        """Fetch profile details via Instagram web client API."""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "X-IG-App-ID": "936619743392459",
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Site": "same-origin",
        }
        if INSTAGRAM_SESSION_ID:
            headers["Cookie"] = f"sessionid={INSTAGRAM_SESSION_ID.strip()};"
        url = f"https://www.instagram.com/api/v1/users/web_profile_info/?username={username}"
        session = await http_client.get_session()
        metrics.incr("http_requests")
        t0 = time.perf_counter()
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    u = data.get("data", {}).get("user")
                    if u:
                        return {
                            "username": u.get("username", username),
                            "full_name": u.get("full_name") or username,
                            "biography": u.get("biography") or "",
                            "is_private": bool(u.get("is_private", False)),
                            "is_verified": bool(u.get("is_verified", False)),
                            "profile_pic_url_hd": u.get("profile_pic_url_hd") or u.get("profile_pic_url"),
                            "followers_count": u.get("edge_followed_by", {}).get("count", 0),
                            "following_count": u.get("edge_follow", {}).get("count", 0),
                            "posts_count": u.get("edge_owner_to_timeline_media", {}).get("count", 0),
                        }
        finally:
            metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)
        return None

    async def _fetch_profile_via_web(self, username: str) -> Optional[Dict[str, Any]]:
        """Fallback to extracting OpenGraph and meta properties from web HTML."""
        headers = {
            "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 16_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.5 Mobile/15E148 Safari/604.1",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        url = f"https://www.instagram.com/{username}/"
        session = await http_client.get_session()
        metrics.incr("http_requests")
        t0 = time.perf_counter()
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    html_text = await resp.text()
                    img_match = re.search(r'<meta\s+property=["\']og:image["\']\s+content=["\']([^"\']+)["\']', html_text)
                    if not img_match:
                        img_match = re.search(r'content=["\']([^"\']+)["\']\s+property=["\']og:image["\']', html_text)

                    if img_match:
                        pic_url = img_match.group(1).replace("&amp;", "&")
                        title_match = re.search(r'<meta\s+property=["\']og:title["\']\s+content=["\']([^"\']+)["\']', html_text)
                        full_name = title_match.group(1) if title_match else username

                        desc_match = re.search(r'<meta\s+property=["\']og:description["\']\s+content=["\']([^"\']+)["\']', html_text)
                        desc = desc_match.group(1) if desc_match else ""

                        followers = 0
                        following = 0
                        posts = 0
                        f_match = re.search(r'([\d.,KMkm]+)\s*Followers', desc, re.I)
                        if f_match:
                            try:
                                followers = int(f_match.group(1).replace(",", "").replace(".", ""))
                            except Exception:
                                pass

                        is_private = 'is_private":true' in html_text or "This Account is Private" in html_text or "Private Account" in desc

                        return {
                            "username": username,
                            "full_name": full_name,
                            "biography": desc,
                            "is_private": is_private,
                            "is_verified": "verified" in html_text.lower(),
                            "profile_pic_url_hd": pic_url,
                            "followers_count": followers,
                            "following_count": following,
                            "posts_count": posts
                        }
        finally:
            metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)
        return None

    async def _fetch_profile_via_ytdlp(self, username: str) -> Optional[Dict[str, Any]]:
        """Fallback to yt-dlp native user channel extractor."""
        loop = asyncio.get_event_loop()

        def _sync():
            opts = {
                "ignoreconfig": True, "quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
            cookie_file = get_instagram_cookie_file()
            if cookie_file:
                opts["cookiefile"] = str(cookie_file)
            if YTDLP_PROXY:
                opts["proxy"] = YTDLP_PROXY
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(f"https://www.instagram.com/{username}/", download=False)

        try:
            info = await loop.run_in_executor(None, _sync)
            if info and info.get("thumbnail"):
                return {
                    "username": username,
                    "full_name": info.get("uploader") or username,
                    "biography": info.get("description") or "",
                    "is_private": False,
                    "is_verified": False,
                    "profile_pic_url_hd": info.get("thumbnail"),
                    "followers_count": info.get("channel_follower_count") or 0,
                    "following_count": 0,
                    "posts_count": 0,
                }
        except Exception:
            pass
        return None

    async def get_instagram_media(self, url: str) -> Tuple[bool, List[Dict[str, Any]], Optional[str]]:
        """
        Extract media items from an Instagram URL.
        Supports:
        - Posts & Reels (Single photo, video, multi-item mixed carousels)
        - Stories
        - Highlights
        """
        if not is_valid_instagram_url(url):
            return False, [], "⚠️ Invalid Instagram link. Please provide a valid Reel, Post, Story, or Highlight link."

        info_tuple = extract_instagram_info(url)
        if not info_tuple:
            return False, [], "⚠️ Could not parse Instagram link."

        category, identifier = info_tuple
        if category == "profile":
            return False, [], "ℹ️ This is a profile URL. Use the Profile Downloader feature to view details and HD DP."

        if category == "live":
            return False, [], (
                "🔴 <b>Access Restricted: Active Live Broadcast</b>\n\n"
                "⚠️ This is an active <b>Instagram Live</b> broadcast and cannot be downloaded while in progress.\n\n"
                "<i>Once the live stream finishes and the creator saves it to their profile as a Reel or Video, send that link to download the complete replay!</i>"
            )

        canonical_url = f"https://www.instagram.com/{category}/{identifier}/"
        cache_key = f"{category}:{identifier}"
        if category != "story":
            cached = self._get_cached_media(cache_key)
            if cached is not None:
                metrics.incr("cache_hits")
                return True, cached, None
        metrics.incr("cache_misses")
        metrics.incr("metadata_extractions")
        meta_start = time.perf_counter()
        last_error = None

        # Smart Adaptive Routing for Ultra-Fast Extraction (< 1-2 seconds):
        # • For posts ("p"): run lightweight public embed HTML/JSON extraction FIRST (0.3s) to prevent 15s yt-dlp photo timeouts.
        # • For reels/tv ("reel", "tv"): run native yt-dlp first (with fast 6s socket timeout) for high-bitrate video streams.
        is_reel = category in ("reel", "reels", "tv")
        if is_reel:
            ordered_extractors = [
                ("yt-dlp", lambda: self._extract_via_ytdlp(canonical_url)),
                ("embed", lambda: self._extract_via_embed_and_html(identifier, category)),
                ("cobalt", lambda: self._extract_via_cobalt(canonical_url))
            ]
        else:
            ordered_extractors = [
                ("embed", lambda: self._extract_via_embed_and_html(identifier, category)),
                ("yt-dlp", lambda: self._extract_via_ytdlp(canonical_url)),
                ("cobalt", lambda: self._extract_via_cobalt(canonical_url))
            ]

        try:
            for name, extractor in ordered_extractors:
                try:
                    res = await extractor()
                    if isinstance(res, tuple):
                        items, err = res
                        if err:
                            last_error = err
                    else:
                        items = res
                    if items:
                        if category != "story":
                            self._set_cached_media(cache_key, items)
                        return True, items, None
                except Exception as e:
                    logger.debug(f"Instagram extraction strategy ({name}) error for {canonical_url}: {e}")

            if category in ("story", "highlight"):
                return False, [], "⚠️ Could not access this Instagram Story or Highlight. It may be expired (stories last 24h) or requires login session."

            if last_error:
                classified = classify_media_restriction(last_error)
                if classified:
                    return False, [], classified[1]
                if "login" in last_error.lower() or "sign in" in last_error.lower() or "checkpoint" in last_error.lower() or "rate-limit for accessing posts anonymously" in last_error.lower():
                    return False, [], "⚠️ Instagram login session required for this post. Add your sessionid or cookies.txt in .env to bypass."

            return False, [], "⚠️ Could not retrieve media from this Instagram post. The post may be restricted or requires Instagram cookies."
        finally:
            metrics.record_timing("metadata", (time.perf_counter() - meta_start) * 1000.0)

    async def _extract_via_embed_and_html(self, shortcode: str, category: str = "p") -> Optional[List[Dict[str, Any]]]:
        """
        Extract photos, videos, and mixed carousels directly from Instagram's public embed and web endpoints.
        Bypasses 'No video formats found' issues for photo and mixed carousels.
        """
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if INSTAGRAM_SESSION_ID:
            headers["Cookie"] = f"sessionid={INSTAGRAM_SESSION_ID.strip()};"

        urls_to_try = [
            f"https://www.instagram.com/p/{shortcode}/embed/captioned/",
            f"https://www.instagram.com/p/{shortcode}/?__a=1&__d=dis",
            f"https://www.instagram.com/{category}/{shortcode}/",
        ]

        session = await http_client.get_session()
        for fetch_url in urls_to_try:
            metrics.incr("http_requests")
            t0 = time.perf_counter()
            try:
                async with session.get(fetch_url, headers=headers, timeout=aiohttp.ClientTimeout(total=3.5)) as resp:
                    if resp.status != 200:
                        continue
                    content_type = resp.headers.get("Content-Type", "")

                    # 1. Check if JSON response (__a=1)
                    if "json" in content_type:
                        data = await resp.json()
                        items = self._parse_instagram_json_payload(data)
                        if items:
                            return items

                    # 2. Check HTML response
                    html_text = await resp.text()
                    items = self._parse_instagram_html_text(html_text)
                    if items:
                        return items
            except Exception as e:
                logger.debug(f"Error fetching {fetch_url}: {e}")
                continue
            finally:
                metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)

        return None

    def _parse_instagram_json_payload(self, data: dict) -> List[Dict[str, Any]]:
        """Parse structured Instagram API JSON items."""
        items: List[Dict[str, Any]] = []
        raw_items = data.get("items") or []
        if not raw_items:
            # Check graphql shortcode_media
            media = data.get("graphql", {}).get("shortcode_media") or {}
            if media:
                return self._parse_graphql_media_node(media)
            return items

        first = raw_items[0]
        # Check carousel
        if first.get("carousel_media"):
            for c_item in first["carousel_media"]:
                v_versions = c_item.get("video_versions")
                img_candidates = c_item.get("image_versions2", {}).get("candidates", [])
                if v_versions:
                    best_vid = max(v_versions, key=lambda v: ((v.get("width") or 0) * (v.get("height") or 0), v.get("type", 0)))
                    items.append({"type": "video", "url": best_vid["url"]})
                elif img_candidates:
                    best_img = max(img_candidates, key=lambda i: (i.get("width") or 0) * (i.get("height") or 0))
                    items.append({"type": "photo", "url": best_img["url"]})
            return items

        # Single video (exact original highest uploaded resolution)
        if first.get("video_versions"):
            best_vid = max(
                first["video_versions"],
                key=lambda v: ((v.get("width") or 0) * (v.get("height") or 0), v.get("type", 0)),
            )
            return [{"type": "video", "url": best_vid["url"]}]
        # Single photo (exact original highest uploaded resolution)
        if first.get("image_versions2", {}).get("candidates"):
            best_img = max(
                first["image_versions2"]["candidates"],
                key=lambda i: (i.get("width") or 0) * (i.get("height") or 0),
            )
            return [{"type": "photo", "url": best_img["url"]}]

        return items

    def _parse_graphql_media_node(self, node: dict) -> List[Dict[str, Any]]:
        """Parse GraphQL shortcode_media node."""
        items: List[Dict[str, Any]] = []
        sidecar = node.get("edge_sidecar_to_children", {}).get("edges", [])
        if sidecar:
            for edge in sidecar:
                child = edge.get("node", {})
                w = child.get("dimensions", {}).get("width", 0)
                h = child.get("dimensions", {}).get("height", 0)
                if child.get("is_video") and child.get("video_url"):
                    items.append({"type": "video", "url": child["video_url"], "width": w, "height": h})
                elif child.get("display_url"):
                    best_url = child["display_url"]
                    if child.get("display_resources"):
                        best_res = max(child["display_resources"], key=lambda r: r.get("config_width", 0))
                        best_url = best_res.get("src") or best_url
                    items.append({"type": "photo", "url": best_url, "width": w, "height": h})
            return items

        if node.get("is_video") and node.get("video_url"):
            return [{"type": "video", "url": node["video_url"]}]
        if node.get("display_url") or node.get("display_resources"):
            best_url = node.get("display_url")
            if node.get("display_resources"):
                best_res = max(node["display_resources"], key=lambda r: r.get("config_width", 0))
                best_url = best_res.get("src") or best_url
            if best_url:
                return [{"type": "photo", "url": best_url}]

        return items

    def _parse_instagram_html_text(self, html_text: str) -> List[Dict[str, Any]]:
        """Parse Instagram HTML embed or post page for photos, videos, and mixed carousels."""
        items: List[Dict[str, Any]] = []

        # 1. Search for edge_sidecar_to_children in script tags
        import json
        sidecar_match = re.search(r'\"edge_sidecar_to_children\":\s*\{\s*\"edges\":\s*(\[.*?\])\s*\}', html_text, re.DOTALL)
        if sidecar_match:
            try:
                edges = json.loads(sidecar_match.group(1))
                for edge in edges:
                    node = edge.get("node", {})
                    w = node.get("dimensions", {}).get("width", 0)
                    h = node.get("dimensions", {}).get("height", 0)
                    if node.get("is_video") and node.get("video_url"):
                        items.append({"type": "video", "url": node["video_url"], "width": w, "height": h})
                    elif node.get("display_url"):
                        best_url = node["display_url"]
                        if node.get("display_resources"):
                            best_res = max(node["display_resources"], key=lambda r: r.get("config_width", 0))
                            best_url = best_res.get("src") or best_url
                        items.append({"type": "photo", "url": best_url, "width": w, "height": h})
                if items:
                    return items
            except Exception:
                pass

        # 2. Check single video_url or display_url in JSON-LD / scripts
        vid_match = re.search(r'\"video_url\":\s*\"([^\"]+)\"', html_text)
        if vid_match:
            try:
                vid_url = vid_match.group(1).encode().decode("unicode-escape").replace(r"\/", "/")
                items.append({"type": "video", "url": vid_url})
                return items
            except Exception:
                pass

        img_match = re.search(r'\"display_url\":\s*\"([^\"]+)\"', html_text)
        if img_match:
            try:
                img_url = img_match.group(1).encode().decode("unicode-escape").replace(r"\/", "/")
                items.append({"type": "photo", "url": img_url})
                return items
            except Exception:
                pass

        # 3. OpenGraph tags in HTML
        og_vid = re.search(r'<meta\s+(?:property|name)=[\"\']og:video(?::secure_url)?[\"\']\s+content=[\"\']([^\"\']+)[\"\']', html_text)
        if og_vid:
            items.append({"type": "video", "url": og_vid.group(1).replace("&amp;", "&")})
            return items

        og_img = re.search(r'<meta\s+(?:property|name)=[\"\']og:image[\"\']\s+content=[\"\']([^\"\']+)[\"\']', html_text)
        if og_img:
            items.append({"type": "photo", "url": og_img.group(1).replace("&amp;", "&")})
            return items

        # 4. EmbeddedMediaImage in public embed
        embed_img = re.search(r'class=[\"\']EmbeddedMediaImage[\"\'][^\>]*src=[\"\']([^\"\']+)[\"\']', html_text)
        if embed_img:
            items.append({"type": "photo", "url": embed_img.group(1).replace("&amp;", "&")})
            return items

        return items

    async def _extract_via_ddinstagram(self, shortcode: str) -> Optional[List[Dict[str, Any]]]:
        """Attempt extraction via ddinstagram mirror for multi-media carousels."""
        url = f"https://www.ddinstagram.com/p/{shortcode}/"
        headers = {
            "User-Agent": "TelegramBot (like TwitterBot)",
            "Accept": "text/html,application/xhtml+xml",
        }
        try:
            session = await http_client.get_session()
            metrics.incr("http_requests")
            t0 = time.perf_counter()
            try:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status == 200:
                        html_text = await resp.text()
                        videos = re.findall(r'<meta\s+(?:property|name)=[\"\']og:video(?::secure_url)?[\"\']\s+content=[\"\']([^\"\']+)[\"\']', html_text)
                        images = re.findall(r'<meta\s+(?:property|name)=[\"\']og:image[\"\']\s+content=[\"\']([^\"\']+)[\"\']', html_text)
                        items = []
                        for v in videos:
                            items.append({"type": "video", "url": v.replace("&amp;", "&")})
                        for im in images:
                            items.append({"type": "photo", "url": im.replace("&amp;", "&")})
                        if items:
                            return items
            finally:
                metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)
        except Exception:
            pass
        return None

    async def _extract_via_cobalt(self, url: str) -> Optional[List[Dict[str, Any]]]:
        """Attempt extraction via public Cobalt API instance."""
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        payload = {
            "url": url,
            "videoQuality": "max"
        }

        # Try popular public cobalt instances
        instances = [
            "https://cobalt-api.kwiatekm.tokyo",
            "https://api.cobalt.tools"
        ]

        session = await http_client.get_session()
        for base_api in instances:
            metrics.incr("http_requests")
            t0 = time.perf_counter()
            try:
                async with session.post(
                    f"{base_api}/",
                    json=payload,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=3.5)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        status = data.get("status")
                        if status in ("stream", "redirect") and data.get("url"):
                            return [{
                                "type": "video",
                                "url": data["url"],
                                "thumbnail_url": None
                            }]
                        elif status == "picker" and data.get("picker"):
                            items = []
                            for item in data["picker"]:
                                item_type = item.get("type", "video")
                                item_url = item.get("url")
                                if item_url:
                                    items.append({
                                        "type": "photo" if item_type == "photo" else "video",
                                        "url": item_url,
                                        "thumbnail_url": item.get("thumb")
                                    })
                            if items:
                                return items
            except Exception:
                continue
            finally:
                metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)

        return None

    async def _extract_via_ytdlp(self, url: str) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """
        Extract media using yt-dlp native Instagram extractor with custom product_info
        interceptor for flawless extraction of photos, reels, and mixed multi-item carousels.
        """
        loop = asyncio.get_event_loop()

        def _sync_ytdlp():
            captured = []
            from yt_dlp.extractor.instagram import InstagramIE

            class CustomInstagramIE(InstagramIE):
                def _extract_product(self, product_info, video_id=None, get_comments=False):
                    if product_info:
                        captured.append(product_info)
                    return super()._extract_product(product_info, video_id, get_comments)

            ydl_opts = {
                "ignoreconfig": True,
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
                "socket_timeout": 6,
            }
            cookie_file = get_instagram_cookie_file()
            if cookie_file:
                ydl_opts["cookiefile"] = str(cookie_file)
            if YTDLP_PROXY:
                ydl_opts["proxy"] = YTDLP_PROXY

            ydl = yt_dlp.YoutubeDL(ydl_opts)
            ie = CustomInstagramIE(ydl)
            last_err = None
            try:
                ie.extract(url)
            except Exception as e:
                last_err = str(e)

            # If we intercepted raw product_info, extract original HD media directly
            if captured:
                p_info = captured[0]
                if isinstance(p_info, list):
                    p_info = p_info[0]

                items = []
                carousel = p_info.get("carousel_media")
                if carousel:
                    for idx, item in enumerate(carousel):
                        v_versions = item.get("video_versions")
                        img_candidates = item.get("image_versions2", {}).get("candidates", [])
                        if v_versions:
                            best_vid = max(v_versions, key=lambda v: (v.get("width", 0) * v.get("height", 0)))
                            items.append({
                                "type": "video",
                                "url": best_vid["url"],
                                "width": best_vid.get("width") or item.get("original_width"),
                                "height": best_vid.get("height") or item.get("original_height"),
                            })
                        elif img_candidates:
                            best_img = max(img_candidates, key=lambda i: (i.get("width", 0) * i.get("height", 0)))
                            items.append({
                                "type": "photo",
                                "url": best_img["url"],
                                "width": best_img.get("width") or item.get("original_width"),
                                "height": best_img.get("height") or item.get("original_height"),
                            })
                        elif item.get("display_uri"):
                            items.append({
                                "type": "photo",
                                "url": item["display_uri"],
                                "width": item.get("original_width"),
                                "height": item.get("original_height"),
                            })
                else:
                    v_versions = p_info.get("video_versions")
                    img_candidates = p_info.get("image_versions2", {}).get("candidates", [])
                    if v_versions:
                        best_vid = max(v_versions, key=lambda v: (v.get("width", 0) * v.get("height", 0)))
                        items.append({
                            "type": "video",
                            "url": best_vid["url"],
                            "width": best_vid.get("width") or p_info.get("original_width"),
                            "height": best_vid.get("height") or p_info.get("original_height"),
                        })
                    elif img_candidates:
                        best_img = max(img_candidates, key=lambda i: (i.get("width", 0) * i.get("height", 0)))
                        items.append({
                            "type": "photo",
                            "url": best_img["url"],
                            "width": best_img.get("width") or p_info.get("original_width"),
                            "height": best_img.get("height") or p_info.get("original_height"),
                        })
                    elif p_info.get("display_uri"):
                        items.append({
                            "type": "photo",
                            "url": p_info["display_uri"],
                            "width": p_info.get("original_width"),
                            "height": p_info.get("original_height"),
                        })

                if items:
                    return items, None

            # Fallback to standard yt-dlp extraction keeping original max resolution (no downscale/upscale)
            def _pick_best_ytdlp_url(item_info: Dict[str, Any]) -> Optional[str]:
                formats = [
                    f for f in (item_info.get("formats") or [])
                    if isinstance(f, dict) and f.get("url")
                ]
                if formats:
                    best_fmt = max(
                        formats,
                        key=lambda f: (
                            1 if (f.get("vcodec") and f.get("vcodec") != "none") else 0,
                            (f.get("width") or 0) * (f.get("height") or 0),
                            float(f.get("tbr") or 0),
                        ),
                    )
                    if best_fmt.get("url"):
                        return best_fmt["url"]
                return item_info.get("url") or item_info.get("thumbnail")

            try:
                info = ydl.extract_info(url, download=False)
                if info:
                    if "entries" in info and info["entries"]:
                        items = []
                        for entry in info["entries"]:
                            if not entry:
                                continue
                            direct_url = _pick_best_ytdlp_url(entry)
                            if direct_url:
                                is_video = bool(entry.get("vcodec") and entry.get("vcodec") != "none") or (entry.get("ext") == "mp4")
                                items.append({
                                    "type": "video" if is_video else "photo",
                                    "url": direct_url,
                                    "thumbnail_url": entry.get("thumbnail"),
                                    "duration": entry.get("duration"),
                                    "width": entry.get("width"),
                                    "height": entry.get("height")
                                })
                        if items:
                            return items, None

                    direct_url = _pick_best_ytdlp_url(info)
                    if direct_url:
                        is_video = bool(info.get("vcodec") and info.get("vcodec") != "none") or (info.get("ext") == "mp4")
                        return [{
                            "type": "video" if is_video else "photo",
                            "url": direct_url,
                            "thumbnail_url": info.get("thumbnail"),
                            "duration": info.get("duration"),
                            "width": info.get("width"),
                            "height": info.get("height")
                        }], None
            except Exception as e:
                if not last_err:
                    last_err = str(e)

            return [], last_err or "No downloadable stream found in this post."

        try:
            items, err = await loop.run_in_executor(None, _sync_ytdlp)
            if items:
                return items, None
            return [], err
        except Exception as e:
            logger.warning(f"yt-dlp extraction failed for Instagram {url}: {e}")
            return [], f"⚠️ Post extraction failed: {str(e)[:80]}"

    async def download_file(self, url: str, dest_path: Path, tracker: Optional[Any] = None) -> bool:
        """Download remote media file via shared HTTP session and async file I/O."""
        metrics.incr("downloads")
        dl_start = time.perf_counter()
        try:
            start_time = time.monotonic()
            if tracker:
                tracker.status = "downloading"

            def _on_chunk(_chunk_len: int, written: int, total_len: int) -> None:
                if not tracker:
                    return
                if total_len > 0 and tracker.total_bytes == 0:
                    tracker.total_bytes = total_len
                tracker.downloaded_bytes = written
                if tracker.total_bytes > 0:
                    tracker.percentage = min(100.0, (written / tracker.total_bytes) * 100.0)
                elapsed = time.monotonic() - start_time
                if elapsed > 0:
                    tracker.speed = written / elapsed
                    if tracker.speed > 0 and tracker.total_bytes > written:
                        tracker.eta = int((tracker.total_bytes - written) / tracker.speed)

            ok, _ = await stream_url_to_file(
                url,
                dest_path,
                timeout_seconds=60.0,
                max_bytes=MAX_UPLOAD_SIZE_BYTES,
                chunk_size=256 * 1024,
                on_chunk=_on_chunk if tracker else None,
            )
            if ok and tracker:
                tracker.percentage = 100.0
                tracker.status = "processing"
            return ok
        except Exception as e:
            logger.error(f"Error downloading {url} to {dest_path}: {e}")
            return False
        finally:
            metrics.record_timing("download", (time.perf_counter() - dl_start) * 1000.0)

    async def download_all_media(
        self,
        media_items: List[Dict[str, Any]],
        job_dir: Path,
        tracker: Optional[Any] = None
    ) -> List[Dict[str, Any]]:
        """
        Download media items into job_dir with bounded concurrency, shared HTTP
        connection pooling, non-blocking async file writes, and aggregate size caps.
        """
        if not media_items:
            return []

        if tracker and len(media_items) == 1:
            item = media_items[0]
            item_type = item["type"]
            ext = "jpg" if item_type == "photo" else "mp4"
            dest_file = job_dir / f"media_1.{ext}"
            ok = await self.download_file(item["url"], dest_file, tracker=tracker)
            if ok and dest_file.exists() and dest_file.stat().st_size > 0:
                return [{**item, "file_path": dest_file, "index": 0}]
            return []

        dl_start = time.perf_counter()
        downloaded = await download_carousel_batch(
            media_items,
            job_dir,
            max_items=self.max_items_limit,
            max_total_bytes=self.max_total_bytes,
            concurrency=self.concurrency,
            tracker=tracker,
            timeout_seconds=60.0,
        )
        metrics.incr("downloads", max(1, len(downloaded)))
        metrics.record_timing("download", (time.perf_counter() - dl_start) * 1000.0)

        return downloaded

    async def get_instagram_audio(self, audio_id_or_url: str) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
        """
        Fetch Instagram audio track metadata and direct stream URL.
        Supports both audio IDs (e.g. '879646403986034') and full URLs.
        Returns: (success, audio_info_dict, error_message)
        """
        clean_id = audio_id_or_url.strip()
        if "instagram.com" in clean_id:
            info_tuple = extract_instagram_info(clean_id)
            if info_tuple and info_tuple[0] == "audio":
                clean_id = info_tuple[1]
            else:
                m = re.search(r"/(?:reels?/audio|audio|music)/([0-9a-zA-Z_-]+)", clean_id)
                if m:
                    clean_id = m.group(1)

        clean_id = clean_id.strip("/").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", clean_id):
            return False, None, "⚠️ Invalid Instagram audio link or ID provided."

        # Strategy 1: Official Instagram Web API (clips/music)
        try:
            info = await self._fetch_audio_via_api(clean_id)
            if info and info.get("audio_url"):
                return True, info, None
        except Exception as e:
            logger.debug(f"Instagram clips/music API failed for audio {clean_id}: {e}")

        # Strategy 2: Web HTML / JSON Scraping
        try:
            info = await self._fetch_audio_via_web(clean_id)
            if info and info.get("audio_url"):
                return True, info, None
        except Exception as e:
            logger.debug(f"Instagram audio web scraping failed for {clean_id}: {e}")

        # Strategy 3: Cobalt API Fallback
        try:
            info = await self._fetch_audio_via_cobalt(clean_id)
            if info and info.get("audio_url"):
                return True, info, None
        except Exception as e:
            logger.debug(f"Cobalt audio extraction failed for {clean_id}: {e}")

        return False, None, "⚠️ Could not retrieve audio stream from this Instagram link. The audio might be restricted or region-locked."

    async def _fetch_audio_via_api(self, audio_id: str) -> Optional[Dict[str, Any]]:
        """Extract Instagram audio track metadata via official web client API."""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "X-IG-App-ID": "936619743392459",
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Site": "same-origin",
        }
        if INSTAGRAM_SESSION_ID:
            headers["Cookie"] = f"sessionid={INSTAGRAM_SESSION_ID.strip()};"

        url = f"https://www.instagram.com/api/v1/clips/music/{audio_id}/"
        session = await http_client.get_session()
        metrics.incr("http_requests")
        t0 = time.perf_counter()
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    raw_track = (
                        data.get("audio_info")
                        or data.get("music_info", {}).get("music_asset_info")
                        or data.get("music_asset_info")
                        or data.get("track")
                        or data
                    )
                    audio_url = (
                        raw_track.get("progressive_download_url")
                        or raw_track.get("audio_src")
                        or raw_track.get("audio_url")
                    )
                    if audio_url:
                        title = raw_track.get("title") or raw_track.get("audio_asset_title") or f"Instagram Audio {audio_id}"
                        artist = raw_track.get("display_artist") or raw_track.get("artist_name") or "Instagram Artist"
                        thumbnail = raw_track.get("cover_artwork_uri") or raw_track.get("cover_artwork_thumbnail_uri")
                        duration_ms = raw_track.get("duration_in_ms") or 0
                        duration = int(duration_ms // 1000) if duration_ms else None

                        return {
                            "id": audio_id,
                            "title": title,
                            "artist": artist,
                            "audio_url": audio_url,
                            "thumbnail_url": thumbnail,
                            "duration": duration
                        }
        finally:
            metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)
        return None

    async def _fetch_audio_via_web(self, audio_id: str) -> Optional[Dict[str, Any]]:
        """Extract Instagram audio track metadata via web HTML scraping."""
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if INSTAGRAM_SESSION_ID:
            headers["Cookie"] = f"sessionid={INSTAGRAM_SESSION_ID.strip()};"

        url = f"https://www.instagram.com/reels/audio/{audio_id}/"
        session = await http_client.get_session()
        metrics.incr("http_requests")
        t0 = time.perf_counter()
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                if resp.status == 200:
                    html_text = await resp.text()

                    # Extract audio stream URL
                    audio_url_match = re.search(r'["\']progressive_download_url["\']\s*:\s*["\']([^"\']+)["\']', html_text)
                    if not audio_url_match:
                        audio_url_match = re.search(r'["\']audio_src["\']\s*:\s*["\']([^"\']+)["\']', html_text)
                    if not audio_url_match:
                        audio_url_match = re.search(r'<meta\s+property=["\']og:audio["\']\s+content=["\']([^"\']+)["\']', html_text)

                    if audio_url_match:
                        audio_url = audio_url_match.group(1).replace("\\u0026", "&").replace("\\/", "/")

                        title_match = re.search(r'["\']audio_asset_title["\']\s*:\s*["\']([^"\']+)["\']', html_text)
                        if not title_match:
                            title_match = re.search(r'<meta\s+property=["\']og:title["\']\s+content=["\']([^"\']+)["\']', html_text)
                        title = title_match.group(1) if title_match else f"Instagram Audio {audio_id}"

                        artist_match = re.search(r'["\']display_artist["\']\s*:\s*["\']([^"\']+)["\']', html_text)
                        if not artist_match:
                            artist_match = re.search(r'["\']artist_name["\']\s*:\s*["\']([^"\']+)["\']', html_text)
                        artist = artist_match.group(1) if artist_match else "Instagram Artist"

                        thumb_match = re.search(r'["\']cover_artwork_uri["\']\s*:\s*["\']([^"\']+)["\']', html_text)
                        if not thumb_match:
                            thumb_match = re.search(r'<meta\s+property=["\']og:image["\']\s+content=["\']([^"\']+)["\']', html_text)
                        thumb_url = thumb_match.group(1).replace("\\u0026", "&").replace("\\/", "/") if thumb_match else None

                        duration = None
                        dur_match = re.search(r'["\']duration_in_ms["\']\s*:\s*([0-9]+)', html_text)
                        if dur_match:
                            duration = int(int(dur_match.group(1)) // 1000)

                        return {
                            "id": audio_id,
                            "title": title,
                            "artist": artist,
                            "audio_url": audio_url,
                            "thumbnail_url": thumb_url,
                            "duration": duration
                        }
        finally:
            metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)
        return None

    async def _fetch_audio_via_cobalt(self, audio_id: str) -> Optional[Dict[str, Any]]:
        """Extract audio via public Cobalt API instance."""
        target_url = f"https://www.instagram.com/reels/audio/{audio_id}/"
        payload = {
            "url": target_url,
            "downloadMode": "audio"
        }
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        instances = [
            "https://api.cobalt.tools"
        ]
        session = await http_client.get_session()
        for base_api in instances:
            metrics.incr("http_requests")
            t0 = time.perf_counter()
            try:
                async with session.post(
                    f"{base_api}/",
                    json=payload,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=3.5)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        status = data.get("status")
                        if status in ("stream", "redirect") and data.get("url"):
                            return {
                                "id": audio_id,
                                "title": f"Instagram Audio {audio_id}",
                                "artist": "Instagram Artist",
                                "audio_url": data["url"],
                                "thumbnail_url": None,
                                "duration": None
                            }
            except Exception:
                continue
            finally:
                metrics.record_timing("http", (time.perf_counter() - t0) * 1000.0)
        return None

    async def download_instagram_audio(
        self,
        audio_info: Dict[str, Any],
        job_dir: Path,
        tracker: Optional[Any] = None
    ) -> Tuple[bool, Optional[Path], Optional[Path], Optional[str]]:
        """
        Download Instagram audio track, convert/tag with ID3 metadata if needed, and download album art thumbnail.
        Returns: (success, audio_file_path, thumbnail_path, error_message)
        """
        audio_url = audio_info.get("audio_url")
        if not audio_url:
            return False, None, None, "No audio download URL found."

        from utils.validators import sanitize_filename
        audio_id = sanitize_filename(str(audio_info.get("id", "track")))
        temp_dest = job_dir / f"ig_audio_raw_{audio_id}.mp3"

        ok = await self.download_file(audio_url, temp_dest, tracker=tracker)
        if not ok or not temp_dest.exists() or temp_dest.stat().st_size == 0:
            return False, None, None, "Failed to download audio file from Instagram."

        # Download cover thumbnail if available
        thumb_path = None
        thumb_url = audio_info.get("thumbnail_url")
        if thumb_url:
            local_thumb = job_dir / f"ig_thumb_{audio_id}.jpg"
            try:
                thumb_ok = await self.download_file(thumb_url, local_thumb)
                if thumb_ok and local_thumb.exists() and local_thumb.stat().st_size > 0:
                    thumb_path = local_thumb
            except Exception as e:
                logger.debug(f"Failed to download Instagram audio thumbnail: {e}")

        clean_title = audio_info.get("title", f"Instagram Audio {audio_id}")
        from utils.validators import sanitize_filename
        final_filename = f"{sanitize_filename(clean_title)}.mp3"
        final_dest = job_dir / final_filename

        from services.ffmpeg_service import ffmpeg_service
        probe = await ffmpeg_service.probe_media(temp_dest)
        codec = next((stream.get("codec_name") for stream in (probe or {}).get("streams", [])
                      if stream.get("codec_type") == "audio"), None)
        if codec != "mp3":
            converted = job_dir / "ig_audio_converted.mp3"
            if not await ffmpeg_service.convert_audio(temp_dest, converted, "mp3", "320"):
                return False, None, thumb_path, "Could not convert Instagram audio to MP3."
            temp_dest.unlink(missing_ok=True)
            temp_dest = converted
        try:
            tagged_ok = await ffmpeg_service.embed_audio_metadata(
                input_path=temp_dest,
                output_path=final_dest,
                title=audio_info.get("title", f"Instagram Audio {audio_id}"),
                artist=audio_info.get("artist", "Instagram"),
                cover_image_path=thumb_path
            )
            if tagged_ok and final_dest.exists() and final_dest.stat().st_size > 0:
                temp_dest.unlink(missing_ok=True)
                return True, final_dest, thumb_path, None
        except Exception as e:
            logger.debug(f"Failed to embed metadata in Instagram audio via ffmpeg: {e}")

        # Fallback: rename raw downloaded file
        temp_dest.rename(final_dest)
        return True, final_dest, thumb_path, None


# Global singleton instagram service
instagram_service = InstagramService()
