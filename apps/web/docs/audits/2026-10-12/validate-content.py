#!/usr/bin/env python3
"""Read-only migration checks against f56a3aa; writes this audit's JSON only.

Run from any directory: python3 apps/web/docs/audits/2026-10-12/validate-content.py
Uses the already available PyYAML; installs no dependencies and runs no shell.
"""

import collections
import csv
import datetime
import hashlib
import json
import pathlib
import re
import subprocess
import urllib.parse

import yaml


HERE = pathlib.Path(__file__).resolve().parent
ROOT = next(p for p in HERE.parents if (p / ".git").exists())
BASE = "f56a3aa"
CONTENT = "apps/web/src/content"
PUBLIC = ROOT / "apps/web/public"
VALIDATION_DATE = "2026-10-13"
URL_PATTERN = re.compile(r"https?://[^\s\]\)\"\'>]+")
POST_PATTERN = re.compile(
    r"https?://(?:www\.)?facebook\.com/(?:groups/[^/]+/(?:posts|permalink)/[^/?#]+|"
    r"[^/]+/posts/[^/?#]+|reel/\d+)"
)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def parse(raw, path):
    match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)(.*)\Z", raw, re.S)
    if not match:
        raise ValueError(f"Invalid Markdown front matter: {path}")
    data = yaml.safe_load(match.group(1))
    return {
        "path": path,
        "id": pathlib.Path(path).stem,
        "section": pathlib.Path(path).parent.name,
        "raw": raw,
        "data": data,
        "body": match.group(2).strip(),
        "sha256": hashlib.sha256(raw.encode()).hexdigest(),
    }


def article_url(record):
    section = record["section"]
    prefix = "report-" if section == "reports" else ""
    return f"https://avku.org/{section}/#{prefix}{record['id']}"


def active(record):
    data = record["data"]
    return not data.get("draft") and not data.get("newsId") and not data.get("reportId")


def field_title(record):
    return record["data"].get("title", record["data"].get("titleFallback", ""))


def field_summary(record):
    return record["data"].get("excerpt", record["data"].get("summaryFallback", ""))


def urls(record):
    return {url.rstrip(".,;") for url in URL_PATTERN.findall(record["raw"])}


def media(record):
    return record["data"].get("media") or []


def asset_references(record):
    data = record["data"]
    result = [data["img"]] if data.get("img") else []
    for item in media(record):
        result.extend(item[key] for key in ("src", "poster") if item.get(key))
    return result


def contains_dict(candidate, required):
    return all(candidate.get(key) == value for key, value in required.items())


def overlap_groups(records, key):
    buckets = collections.defaultdict(list)
    for record in records:
        value = key(record)
        if value:
            buckets[value].append(record["id"])
    return [ids for ids in buckets.values() if len(ids) > 1]


def js_translation(source, publication_id, field):
    """Read existing static string fallbacks; do not execute JavaScript."""
    block = re.search(r'"' + re.escape(publication_id) + r'"\s*:\s*\{(.*?)\}', source, re.S)
    if not block:
        return None
    value = re.search(r'\b' + re.escape(field) + r'\s*:\s*("(?:\\.|[^"\\])*")', block.group(1))
    return json.loads(value.group(1)) if value else None


paths = git("ls-tree", "-r", "--name-only", BASE, "--", CONTENT).decode().splitlines()
paths = [p for p in paths if p.endswith((".md", ".mdx"))]
baseline = {path: parse(git("show", f"{BASE}:{path}").decode(), path) for path in paths}
old_news_component = git("show", f"{BASE}:apps/web/src/components/pages/NewsPage.astro").decode()
current_reports_component = (ROOT / "apps/web/src/components/pages/ReportsPage.astro").read_text()
current = {}
for section in ("news", "reports"):
    for path in sorted((ROOT / CONTENT / section).glob("*.md")):
        relative = path.relative_to(ROOT).as_posix()
        current[relative] = parse(path.read_text(), relative)

with (HERE / "changes.csv").open(newline="") as stream:
    changes = list(csv.DictReader(stream))
with (HERE / "inventory.csv").open(newline="") as stream:
    inventory = list(csv.DictReader(stream))
with (HERE / "review-required.csv").open(newline="") as stream:
    pending_reviews = list(csv.DictReader(stream))

errors = []
warnings = []
migrations = []


def require(condition, code, detail, context=None):
    if not condition:
        errors.append({"code": code, "detail": detail, "context": context})
    return bool(condition)


published_before = [record for record in baseline.values() if active(record)]
published_now = [record for record in current.values() if active(record)]
aliases_now = [record for record in current.values() if record["data"].get("newsId") or record["data"].get("reportId")]
drafts_before = [record for record in baseline.values() if record["data"].get("draft")]
require(len(published_before) == 249 and len(drafts_before) == 1, "baseline_counts", "Expected 249 published records and one draft")
require(len(changes) == 47, "change_count", "Expected exactly 47 documented migrations")
require(collections.Counter(row["action"] for row in changes) == {"move_to_reports": 7, "move_to_news": 33, "merge_into_news": 7}, "action_counts", "Migration action counts differ")
require(collections.Counter(record["section"] for record in published_now) == {"news": 37, "reports": 206}, "current_counts", "Expected 37 news and 206 reports")
require(len(aliases_now) == 47, "alias_count", "Expected exactly 47 compatibility records")
for row in inventory:
    old = baseline.get(row["file_before"])
    require(old is not None and old["sha256"] == row["sha256_before"], "inventory_baseline_mismatch", "Inventory hash must equal the actual Git baseline", row["id_before"])

source_paths = {row["file_before"] for row in changes}
target_paths = {row["canonical_file_after"] for row in changes}
unchanged = []
for path, old in baseline.items():
    if path not in source_paths and path not in target_paths:
        ok = path in current and current[path]["raw"] == old["raw"]
        require(ok, "unrelated_content_changed", "Original content outside documented sources and merge targets must be byte-for-byte unchanged", path)
        unchanged.append({"path": path, "sha256": old["sha256"], "unchanged": ok, "draft": bool(old["data"].get("draft"))})
require(set(current) - set(baseline) == target_paths - set(baseline), "unexpected_new_content", "New Markdown files must be exactly the documented new canonical targets")
require(set(baseline) <= set(current), "deleted_original_file", "All original Markdown paths must remain")

for row in changes:
    old = baseline.get(row["file_before"])
    alias = current.get(row["file_before"])
    canonical = current.get(row["canonical_file_after"])
    require(old is not None and alias is not None and canonical is not None, "migration_file_missing", "Source, compatibility record and target must exist", row["id_before"])
    if not all((old, alias, canonical)):
        continue
    data = canonical["data"]
    checks = {}
    checks["canonical_is_active"] = require(active(canonical), "canonical_not_active", "Target cannot be a draft or another alias", row["id_before"])
    alias_key = "reportId" if row["section_before"] == "news" else "newsId"
    checks["alias_points_to_expected_target"] = require(alias["data"].get(alias_key) == row["target_id"], "alias_target_mismatch", "Compatibility ID differs from documented target", row["id_before"])
    checks["alias_original_date_preserved"] = require(alias["data"].get("dateISO") == old["data"]["dateISO"], "alias_date_changed", "Old record date must remain", row["id_before"])
    checks["alias_original_title_preserved"] = require(field_title(alias) == field_title(old), "alias_title_changed", "Old record title must remain", row["id_before"])
    merged = row["action"] == "merge_into_news"
    date_preserved = (data.get("dateISO") == old["data"]["dateISO"] or (merged and f"Дата публікації матеріалу в архіві сайту: {old['data']['dateISO']}." in canonical["body"]))
    checks["original_publication_date_preserved"] = require(date_preserved, "publication_date_lost", "Publication date must remain as canonical date or explicit dated merge section", row["id_before"])
    checks["original_publication_time_preserved"] = require(not old["data"].get("dateTimeISO") or data.get("dateTimeISO") == old["data"]["dateTimeISO"], "publication_time_lost", "Original timestamp differs or is missing", row["id_before"])
    checks["original_title_preserved"] = require(field_title(canonical) == field_title(old) or (merged and f"### {field_title(old)}" in canonical["body"]), "title_lost", "Original title must remain verbatim or as a merge heading", row["id_before"])
    original_summary = field_summary(old)
    checks["original_summary_preserved"] = require(original_summary == field_summary(canonical) or original_summary in canonical["body"], "summary_lost", "Full original summary must remain even when the card excerpt is shortened", row["id_before"])
    checks["original_full_body_preserved"] = require(not old["body"] or old["body"] in canonical["body"], "body_lost", "Full original Markdown body must remain verbatim", row["id_before"])
    if not merged:
        expected_body = old["body"] if row["action"] == "move_to_reports" else original_summary + ("\n\n" + old["body"] if old["body"] else "")
        checks["no_unattributed_body_text_added"] = require(canonical["body"] == expected_body, "unattributed_body_text_added", "A moved body must consist only of its exact existing source text and original summary", row["id_before"])
        checks["card_excerpt_uses_existing_text"] = require(row["action"] != "move_to_news" or original_summary.startswith(field_summary(canonical)), "unattributed_excerpt_added", "A shortened card excerpt must be an unchanged prefix of the original summary", row["id_before"])
    checks["all_original_media_metadata_preserved"] = require(all(any(contains_dict(item, required) for item in media(canonical)) for required in media(old)), "media_metadata_lost", "An original src/type/poster/href/alt/caption is missing or altered", row["id_before"])
    cover = old["data"].get("img")
    cover_metadata = {"src": cover}
    if old["data"].get("imgAlt"):
        cover_metadata["alt"] = old["data"]["imgAlt"]
    if old["data"].get("imgAltEn"):
        cover_metadata["altEn"] = old["data"]["imgAltEn"]
    checks["original_news_cover_preserved"] = require(not cover or data.get("img") == cover or any(contains_dict(item, cover_metadata) for item in media(canonical)), "cover_lost", "Original cover must remain as cover or matching media with its alt text", row["id_before"])
    if not merged:
        expected_media_count = len(media(old)) + (1 if cover and not any(item.get("src") == cover for item in media(old)) else 0)
        checks["no_extra_or_duplicate_media_added"] = require(len(media(canonical)) == expected_media_count, "extra_media_added", "Moved media may contain only the original items plus a former news cover", row["id_before"])
    original_external_urls = urls(old)
    missing_urls = sorted(original_external_urls - urls(canonical))
    checks["all_external_links_preserved"] = require(not missing_urls, "external_link_lost", missing_urls, row["id_before"])
    checks["social_link_preserved"] = require(not old["data"].get("social", {}).get("href") or old["data"]["social"]["href"] in urls(canonical), "social_link_lost", "Social source URL is missing", row["id_before"])
    checks["donation_metadata_preserved"] = require(not old["data"].get("donation") or data.get("donation") == old["data"]["donation"] or all(str(value) in canonical["raw"] for value in old["data"]["donation"].values()), "donation_metadata_lost", "Donation information is missing", row["id_before"])
    checks["document_metadata_preserved"] = require(all(any(contains_dict(item, doc) for item in data.get("docs", [])) or all(str(value) in canonical["raw"] for value in doc.values()) for doc in old["data"].get("docs", [])), "document_metadata_lost", "Document labels or URLs are missing", row["id_before"])
    if not merged:
        for original_key, new_key in (("titleEn", "titleEn"), ("excerptEn", "summaryEn") if old["section"] == "news" else ("summaryEn", "excerptEn")):
            if old["data"].get(original_key):
                checks[original_key + "_preserved"] = require(data.get(new_key) == old["data"][original_key], "translation_lost", f"{original_key} must map to {new_key}", row["id_before"])
    expected_category = old["data"].get("categoryKey") if row["action"] == "move_to_reports" else None
    if expected_category:
        checks["relocated_report_category"] = require(data.get("category") == expected_category and data.get("category") in ("zsu", "humanitarian"), "relocated_report_category", "Relocated aid report category differs from the original subject", row["id_before"])
        old_english_title = old["data"].get("titleEn") or js_translation(old_news_component, old["id"], "title")
        old_english_summary = old["data"].get("excerptEn") or js_translation(old_news_component, old["id"], "excerpt")
        old_english_alt = old["data"].get("imgAltEn") or js_translation(old_news_component, old["id"], "imgAlt")
        rendered_english_title = data.get("titleEn") or js_translation(current_reports_component, canonical["id"], "title")
        rendered_english_summary = data.get("summaryEn") or js_translation(current_reports_component, canonical["id"], "summary")
        checks["existing_rendered_english_title_preserved"] = require(not old_english_title or old_english_title == rendered_english_title, "rendered_english_title_lost", "An existing NewsPage English fallback must survive relocation; generic report title is insufficient", row["id_before"])
        checks["existing_rendered_english_summary_preserved"] = require(not old_english_summary or old_english_summary == rendered_english_summary, "rendered_english_summary_lost", "An existing NewsPage English fallback must survive relocation; generic report summary is insufficient", row["id_before"])
        checks["existing_rendered_english_cover_alt_preserved"] = require(not old_english_alt or any(item.get("src") == cover and item.get("altEn") == old_english_alt for item in media(canonical)), "rendered_english_alt_lost", "Existing English cover alt must survive as media altEn", row["id_before"])
    migrations.append({
        "old_id": old["id"], "action": row["action"], "canonical_id": canonical["id"],
        "old_url": article_url(old), "canonical_url": article_url(canonical),
        "baseline_sha256": old["sha256"], "canonical_sha256": canonical["sha256"],
        "checks": checks, "all_checks_passed": all(checks.values()),
        "card_excerpt_shortened_original_retained_in_body": original_summary != field_summary(canonical) and original_summary in canonical["body"],
        "original_media_count": len(media(old)), "original_body_length": len(old["body"]),
        "original_docs_count": len(old["data"].get("docs", [])),
        "original_donation_present": bool(old["data"].get("donation")),
        "source_verification": "Preservation of existing site content only; Facebook not independently verified",
    })

for alias in aliases_now:
    data = alias["data"]
    keys = [key for key in ("newsId", "reportId") if data.get(key)]
    require(len(keys) == 1, "ambiguous_alias", "Exactly one target collection is required", alias["id"])
    if len(keys) != 1:
        continue
    section = "news" if keys[0] == "newsId" else "reports"
    target = current.get(f"{CONTENT}/{section}/{data[keys[0]]}.md")
    require(target is not None and active(target), "alias_target_invalid", "Every alias must point directly to existing canonical content", alias["id"])

forum_rows = [row for row in changes if row["target_id"] == "2025-12-06-svyatoshyn-volunteer-forum"]
fair_rows = [row for row in changes if row["target_id"] == "2026-06-14-solomianskyi-charity-fair"]
require(len(forum_rows) == 6 and len(fair_rows) == 1, "merger_scope", "Only six forum parts and the duplicate fair may be merged")
forum = current[f"{CONTENT}/news/2025-12-06-svyatoshyn-volunteer-forum.md"]
forum_sources = [baseline[row["file_before"]] for row in forum_rows]
require(all("форум" in (field_title(record) + field_summary(record)).lower() and "святошин" in (field_title(record) + field_summary(record)).lower() for record in forum_sources), "forum_episode_mismatch", "All merged forum parts must explicitly reference the Sviatoshyn forum")
require(sum(len(media(record)) for record in forum_sources) == 25 and len(media(forum)) == 25, "forum_media_count", "All 25 forum photos must remain")
starlink_path = f"{CONTENT}/reports/report-2025-starlink-3-corps-forum.md"
require(current[starlink_path]["raw"] == baseline[starlink_path]["raw"] and active(current[starlink_path]), "starlink_report_changed", "The distinct completed Starlink aid report must remain separate and unchanged")
fair_old_news = baseline[f"{CONTENT}/news/2026-06-14-solomianskyi-charity-fair.md"]
fair_old_report = baseline[f"{CONTENT}/reports/report-2026-solomianskyi-charity-fair.md"]
fair = current[f"{CONTENT}/news/2026-06-14-solomianskyi-charity-fair.md"]
require(fair_old_news["data"]["href"] == fair_old_report["data"]["social"]["href"], "fair_source_mismatch", "The duplicate fair records must share the same specific Facebook post")
require(fair_old_news["body"] in fair["body"] and fair_old_report["body"] in fair["body"], "fair_source_text_lost", "Both original fair texts must remain")
require(all(fair["data"].get(key) == value for key, value in fair_old_news["data"].items()), "fair_original_metadata_changed", "The pre-existing canonical fair news metadata must remain unchanged")
fair_expected_body = fair_old_news["body"] + "\n\n### " + field_title(fair_old_report) + "\n\nДата публікації матеріалу в архіві сайту: " + fair_old_report["data"]["dateISO"] + ".\n\n" + field_summary(fair_old_report) + "\n\n" + fair_old_report["body"]
require(fair["body"] == fair_expected_body, "fair_added_source_claim", "The combined fair body must consist exactly of the two existing source texts and archive section labels")
forum_unmatched_body = forum["body"]
require(forum_unmatched_body.startswith(field_summary(forum) + "\n\n"), "forum_intro_mismatch", "Forum overview must match its card excerpt")
forum_unmatched_body = forum_unmatched_body.removeprefix(field_summary(forum) + "\n\n")
for source in forum_sources:
    section = "### " + field_title(source) + "\n\nДата публікації матеріалу в архіві сайту: " + source["data"]["dateISO"] + ".\n\n" + field_summary(source) + ("\n\n" + source["body"] if source["body"] else "")
    require(section in forum_unmatched_body, "forum_source_section_changed", "Original title, date and full summary must form an intact forum section", source["id"])
    forum_unmatched_body = forum_unmatched_body.replace(section, "", 1)
require(not forum_unmatched_body.strip(), "forum_added_source_claim", "Outside its overview the forum body may contain only its six original sections")

missing_assets = []
missing_draft_assets = []
for record in current.values():
    for src in asset_references(record):
        if not src.startswith(("http://", "https://")):
            path = PUBLIC / urllib.parse.unquote(src.lstrip("/"))
            if not path.is_file():
                item = {"record": record["id"], "src": src}
                if record["data"].get("draft"):
                    missing_draft_assets.append(item)
                else:
                    missing_assets.append(item)
require(not missing_assets, "missing_local_asset", missing_assets)
if missing_draft_assets:
    warnings.append({"code": "preexisting_unpublished_example_placeholder", "items": missing_draft_assets, "baseline_record_unchanged": all(current[record["path"]]["raw"] == record["raw"] for record in drafts_before), "impact": "Unpublished example is excluded from all public collections; no migrated active record has this asset"})
asset_diff = git("diff", "--name-only", BASE, "--", "apps/web/public").decode().splitlines()
require(not asset_diff, "original_asset_modified", "Original public media files must not be modified", asset_diff)

exact_signature = lambda record: json.dumps({"title": field_title(record), "summary": field_summary(record), "body": record["body"], "media": media(record)}, ensure_ascii=False, sort_keys=True)
exact_duplicates = overlap_groups(published_now, exact_signature)
require(not exact_duplicates, "exact_duplicate_canonical_content", "Fully identical canonical content records found", exact_duplicates)
exact_title_duplicates = overlap_groups(published_now, lambda record: field_title(record).strip().casefold())
post_map = collections.defaultdict(set)
for record in published_now:
    for post in POST_PATTERN.findall(record["raw"]):
        post_map[post].add(record["id"])
shared_posts = [{"source": post, "ids": sorted(ids)} for post, ids in post_map.items() if len(ids) > 1]
if exact_title_duplicates or shared_posts:
    warnings.append({"code": "possible_canonical_overlap", "titles": exact_title_duplicates, "specific_shared_facebook_posts": shared_posts})

result = {
    "validation_date": VALIDATION_DATE,
    "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    "source_audit_date": "2026-10-12",
    "base_commit": git("rev-parse", BASE).decode().strip(),
    "head_commit": git("rev-parse", "HEAD").decode().strip(),
    "scope": "Independent read-only verification of the 47 existing migrations against Git; no old content rework, Facebook import or deployment",
    "status": "passed_with_documented_source_limitations" if not errors else "failed",
    "counts": {
        "baseline_published": len(published_before), "baseline_drafts": len(drafts_before),
        "canonical_news": sum(record["section"] == "news" for record in published_now),
        "canonical_reports": sum(record["section"] == "reports" for record in published_now),
        "canonical_total": len(published_now), "compatibility_aliases": len(aliases_now),
        "documented_migrations": len(changes), "migration_passes": sum(record["all_checks_passed"] for record in migrations),
        "unchanged_original_files": sum(record["unchanged"] for record in unchanged),
        "new_canonical_files": len(set(current) - set(baseline)),
        "baseline_asset_references": sum(len(asset_references(record)) for record in published_before),
        "current_asset_references_including_covers_and_drafts": sum(len(asset_references(record)) for record in current.values()),
        "missing_local_assets": len(missing_assets), "modified_original_media_files": len(asset_diff),
        "preexisting_missing_draft_placeholder_assets": len(missing_draft_assets),
        "fully_identical_canonical_records": len(exact_duplicates),
        "unchanged_individual_source_review_flags": sum(row["review_type"] == "individual_material" for row in pending_reviews),
    },
    "mergers": {
        "fair": {"specific_original_facebook_source_shared": fair_old_news["data"]["href"], "old_news_metadata_unchanged": True, "both_source_texts_preserved": True, "report_photos_preserved": len(media(fair_old_report)), "no_fundraising_amount_or_drone_delivery_added": True},
        "forum": {"source_ids": [record["id"] for record in forum_sources], "photos": len(media(forum)), "main_archived_publication_date": forum["data"]["dateISO"], "dates_of_original_parts": [record["data"]["dateISO"] for record in forum_sources], "same_event_evidence": "All original titles/summaries explicitly describe the First Sviatoshyn District Volunteer Forum; some identify continuation/recap", "separate_starlink_report_unchanged": True, "actual_event_date_not_revalidated": True},
    },
    "report_classification": {
        "newly_relocated_reports": [{"id": record["canonical_id"], "title": field_title(current[f"{CONTENT}/reports/{record['canonical_id']}.md"]), "category": current[f"{CONTENT}/reports/{record['canonical_id']}.md"]["data"]["category"], "evidence_limit": "Existing news described completed aid delivery or receipt; original facts and date not reverified on Facebook"} for record in migrations if record["action"] == "move_to_reports"],
        "canonical_category_counts": dict(collections.Counter(record["data"].get("category") for record in published_now if record["section"] == "reports")),
        "archived_content_limit": "Classification/content of the untouched old reports has not been reworked. The 14 documented individual source-review cases and possible event overlaps remain unresolved.",
    },
    "migrations": migrations,
    "unchanged_originals": unchanged,
    "canonical_overlap_checks": {"full_content_duplicates": exact_duplicates, "identical_titles": exact_title_duplicates, "specific_shared_facebook_posts": shared_posts},
    "known_unresolved_reviews": [{key: row[key] for key in ("review_type", "ids", "reason", "decision")} for row in pending_reviews],
    "intentional_presentation_changes": [
        "31 moved news excerpts are shortened; full original summaries remain verbatim in their canonical body.",
        "Original social.href becomes news.href/sourceLabel when appropriate; source links remain public and unchanged.",
        "Original news cover becomes report media with original alt and explicit English alt when available.",
        "Unused report titleKey/summaryKey lookup identifiers and news showOnHome/local /gallery metadata do not control the new canonical data flow; factual title, summary, text, links and media remain.",
        "New forum overview title and excerpt summarize the preserved original parts; original titles and publication dates remain in dated body sections.",
    ],
    "regressions_detected_and_fixed_during_validation": [
        {
            "id": "report-2026-02-12-kharkiv-16-corps-5201",
            "issue": "The initial relocated report lost the existing NewsPage English title/summary/cover-alt fallback and would render generic report text.",
            "correction": "Root agent copied the exact pre-existing translations into titleEn, summaryEn, media.altEn and sourceLabelEn of this new report only.",
            "final_verification": "Existing rendered English title, summary and cover alt pass the checks against the Git baseline fallback strings; no new fact or date was added.",
        }
    ],
    "limitations": [
        "No Facebook post was independently fetched or verified during this validation. Date preservation does not prove an actual event/aid transfer date.",
        "No assertion is made that all historical content is source-verified or that all semantic event duplicates have been resolved.",
        "Known different-year net-weaving overlap, possible GUR certificate overlap and Day of Peace cases remain documented, with original dates intact.",
        "This check validates source Markdown and local files; build output, browser interactions and deployment are checked separately.",
    ],
    "errors": errors,
    "warnings": warnings,
    "reproduction": {"script": str(pathlib.Path(__file__).relative_to(ROOT)), "command": "python3 apps/web/docs/audits/2026-10-12/validate-content.py", "dependencies": "Python standard library and already installed PyYAML; no installation performed", "writes": "Only apps/web/docs/audits/2026-10-12/content-validation.json"},
}
(HERE / "content-validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
print(json.dumps({"status": result["status"], "counts": result["counts"], "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
raise SystemExit(1 if errors else 0)
