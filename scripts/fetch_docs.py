# /// script
# requires-python = ">=3.11"
# dependencies = ["httpx", "markdownify"]
# ///
"""Fetch the Aplos Open API help-center articles into docs/aplos-api/.

The help-center HTML pages sit behind Cloudflare, so this uses the public
Zendesk Help Center API instead. Re-run with: uv run scripts/fetch_docs.py
"""

import json
import re
import zipfile
from pathlib import Path

import httpx
from markdownify import markdownify

SECTION_ID = 34126779266957
BASE = "https://help.aplos.com/api/v2/help_center/en-us"
OUT = Path(__file__).resolve().parent.parent / "docs" / "aplos-api"


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def main() -> None:
    client = httpx.Client(headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True, timeout=30)

    articles = []
    url = f"{BASE}/sections/{SECTION_ID}/articles.json?per_page=100&sort_by=position"
    while url:
        data = client.get(url).raise_for_status().json()
        articles.extend(data["articles"])
        url = data.get("next_page")

    (OUT / "raw").mkdir(parents=True, exist_ok=True)
    (OUT / "raw" / "articles.json").write_text(json.dumps(articles, indent=2))

    # Map article IDs to local filenames so cross-links point at local copies.
    names = {a["id"]: f"{i:02d}-{slugify(a['title'])}" for i, a in enumerate(articles, 1)}

    index = [
        "# Aplos Open API reference (local mirror)",
        "",
        f"Source: https://help.aplos.com/hc/en-us/sections/{SECTION_ID}",
        "",
    ]
    for a in articles:
        name = names[a["id"]]
        body = a["body"] or ""
        (OUT / "raw" / f"{name}.html").write_text(body)

        md = markdownify(body, heading_style="ATX", code_language="")
        for aid, local in names.items():
            md = re.sub(
                rf"https://help\.aplos\.com/hc/en-us/articles/{aid}[^)\s]*", f"{local}.md", md
            )
        md = re.sub(r"\n{3,}", "\n\n", md).strip()

        header = (
            f"---\ntitle: {a['title']}\nsource: {a['html_url']}\n"
            f"article_id: {a['id']}\nupdated_at: {a['updated_at']}\n---\n\n# {a['title']}\n\n"
        )

        attachments = (
            client.get(f"{BASE}/articles/{a['id']}/attachments.json").raise_for_status().json()
        )
        att_lines = []
        for att in attachments["article_attachments"]:
            dest = OUT / "attachments" / att["file_name"]
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(client.get(att["content_url"]).raise_for_status().content)
            att_lines.append(f"- [{att['file_name']}](attachments/{att['file_name']})")
            if dest.suffix == ".zip":
                with zipfile.ZipFile(dest) as zf:
                    members = [
                        m
                        for m in zf.namelist()
                        if not m.startswith("__MACOSX/") and not m.endswith(".DS_Store")
                    ]
                    zf.extractall(OUT / "examples" / dest.stem, members=members)
        if att_lines:
            md += "\n\n## Attachments\n\n" + "\n".join(att_lines)

        (OUT / f"{name}.md").write_text(header + md + "\n")
        index.append(f"- [{a['title']}]({name}.md)")
        print(f"saved {name}.md ({len(att_lines)} attachments)")

    (OUT / "README.md").write_text("\n".join(index) + "\n")


if __name__ == "__main__":
    main()
