
import os
import re
import time
import logging
import requests
import pandas as pd

from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse, urldefrag
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree as ET
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError



BASE_URL = "https://prioriedu.com/"

USER_AGENT = "PrioriWebsiteAuditBot/1.0"

MAX_PAGES = 100
REQUEST_DELAY = 1.5

OUTPUT_DIR = "output"

os.makedirs(OUTPUT_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(levelname)s: %(message)s"
)



pages_data = []
headings_data = []
links_data = []
images_data = []
errors_data = []

visited_urls = set()



session = requests.Session()

session.headers.update({
    "User-Agent": USER_AGENT
})



BASE_HOST = urlparse(BASE_URL).netloc.lower()


def normalize_url(url):

    if not url:
        return None

    url = urljoin(BASE_URL, url)

    url, _ = urldefrag(url)

    parsed = urlparse(url)

    
    if parsed.scheme not in ("http", "https"):
        return None

    if parsed.netloc.lower() != BASE_HOST:
        return None

    
    if parsed.query:
        return None

    
    if re.search(
        r"\.(pdf|jpg|jpeg|png|gif|webp|svg|zip|css|js|ico|woff2?)$",
        parsed.path,
        re.IGNORECASE
    ):
        return None

    return url


robots = RobotFileParser()

robots_url = urljoin(BASE_URL, "robots.txt")

try:

    response = session.get(
        robots_url,
        timeout=20
    )

    if response.status_code == 200:

        robots.set_url(robots_url)
        robots.parse(response.text.splitlines())

        logging.info("robots.txt loaded")

    else:

        robots = None

        logging.warning(
            "robots.txt unavailable. Check the site's crawling policy."
        )

except requests.RequestException as error:

    robots = None

    logging.warning(
        "Could not read robots.txt: %s", error
    )


def is_allowed(url):

    if robots is None:
        return False

    return robots.can_fetch(USER_AGENT, url)


def get_sitemap_locations():

    locations = []

    if robots is not None:

        try:
            for item in robots.site_maps() or []:
                locations.append(item)
        except Exception:
            pass

    
    locations.extend([
        urljoin(BASE_URL, "sitemap.xml"),
        urljoin(BASE_URL, "sitemap_index.xml"),
        urljoin(BASE_URL, "sitemap-index.xml"),
    ])

    return list(dict.fromkeys(locations))


def read_sitemap(sitemap_url, discovered=None):

    if discovered is None:
        discovered = set()

    if sitemap_url in discovered:
        return []

    discovered.add(sitemap_url)

    try:

        response = session.get(
            sitemap_url,
            timeout=20
        )

        if response.status_code != 200:
            return []

        root = ET.fromstring(response.content)

        results = []

        for element in root.iter():

            if element.tag.endswith("loc") and element.text:

                location = element.text.strip()

                if location.endswith(".xml"):

                    results.extend(
                        read_sitemap(location, discovered)
                    )

                else:

                    normalized = normalize_url(location)

                    if normalized:
                        results.append(normalized)

        return results

    except Exception as error:

        logging.warning(
            "Sitemap error: %s - %s",
            sitemap_url,
            error
        )

        return []


def discover_sitemap_pages():

    all_urls = []

    for sitemap in get_sitemap_locations():

        logging.info("Checking sitemap: %s", sitemap)

        all_urls.extend(read_sitemap(sitemap))

    return list(dict.fromkeys(all_urls))


def extract_page_data(page, url):

    response = page.goto(
        url,
        wait_until="domcontentloaded",
        timeout=60000
    )

    page.wait_for_timeout(1200)

    
    html = page.content()

    soup = BeautifulSoup(
        html,
        "html.parser"
    )

    final_url = page.url

    

    title = (
        soup.title.get_text(strip=True)
        if soup.title else ""
    )
    

    meta_description = soup.find(
        "meta",
        attrs={"name": "description"}
    )

    description = (
        meta_description.get("content", "").strip()
        if meta_description else ""
    )
    

    canonical_tag = soup.find(
        "link",
        rel=lambda value: value and "canonical" in value
    )

    canonical = (
        canonical_tag.get("href", "")
        if canonical_tag else ""
    )
    

    robots_meta = soup.find(
        "meta",
        attrs={"name": "robots"}
    )

    robots_content = (
        robots_meta.get("content", "")
        if robots_meta else ""
    )

    
    

    og_title = soup.find(
        "meta",
        property="og:title"
    )

    og_description = soup.find(
        "meta",
        property="og:description"
    )

    og_image = soup.find(
        "meta",
        property="og:image"
    )

    

    main_content = soup.find("main")

    if main_content is None:
        main_content = soup.body or soup

    
    for unwanted in main_content.find_all(
        ["script", "style", "noscript", "svg"]
    ):
        unwanted.decompose()

    page_text = main_content.get_text(
        separator=" ",
        strip=True
    )
    

    for heading in main_content.find_all(
        ["h1", "h2", "h3", "h4", "h5", "h6"]
    ):

        headings_data.append({
            "Page URL": final_url,
            "Heading Tag": heading.name,
            "Heading Text": heading.get_text(
                " ",
                strip=True
            )
        })
    

    discovered_links = []

    for anchor in soup.find_all("a", href=True):

        raw_url = anchor["href"]

        absolute_url = urljoin(
            final_url,
            raw_url
        )

        internal_url = normalize_url(
            absolute_url
        )

        link_type = (
            "Internal"
            if internal_url
            else "External"
        )

        links_data.append({
            "Source Page": final_url,
            "Link Text": anchor.get_text(
                " ",
                strip=True
            ),
            "Link URL": absolute_url,
            "Link Type": link_type
        })

        if internal_url and internal_url not in visited_urls:
            discovered_links.append(internal_url)
    

    for img in soup.find_all("img"):

        image_src = (
            img.get("src")
            or img.get("data-src")
            or img.get("data-lazy-src")
            or ""
        )

        image_url = (
            urljoin(final_url, image_src)
            if image_src else ""
        )

        images_data.append({
            "Page URL": final_url,
            "Image URL": image_url,
            "Alt Text": img.get("alt", ""),
            "Width": img.get("width", ""),
            "Height": img.get("height", "")
        })
    

    pages_data.append({

        "URL": final_url,

        "HTTP Status": (
            response.status
            if response else ""
        ),

        "Page Title": title,

        "Title Length": len(title),

        "Meta Description": description,

        "Description Length": len(description),

        "Canonical URL": canonical,

        "Meta Robots": robots_content,

        "OG Title": (
            og_title.get("content", "")
            if og_title else ""
        ),

        "OG Description": (
            og_description.get("content", "")
            if og_description else ""
        ),

        "OG Image": (
            og_image.get("content", "")
            if og_image else ""
        ),

        "H1 Count": len(main_content.find_all("h1")),

        "H2 Count": len(main_content.find_all("h2")),

        "Page Content": page_text,

        "Word Count": len(page_text.split()),

        "Scraped At": datetime.now(
            timezone.utc
        ).isoformat()

    })

    logging.info(
        "Successfully scraped: %s",
        final_url
    )

    return discovered_links


def crawl_website():

    sitemap_urls = discover_sitemap_pages()

    queue = [BASE_URL] + sitemap_urls

    queue = list(dict.fromkeys(
        url for url in queue
        if normalize_url(url)
    ))

    logging.info(
        "Initial discovered pages: %s",
        len(queue)
    )

    with sync_playwright() as p:

        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page()

        page.set_default_timeout(20000)

        while queue and len(visited_urls) < MAX_PAGES:

            current_url = queue.pop(0)

            current_url = normalize_url(current_url)

            if not current_url:
                continue

            if current_url in visited_urls:
                continue

            visited_urls.add(current_url)

            if not is_allowed(current_url):

                logging.warning(
                    "Blocked by robots.txt: %s",
                    current_url
                )

                continue

            try:

                new_links = extract_page_data(
                    page,
                    current_url
                )

                for link in new_links:

                    if (
                        link not in visited_urls
                        and link not in queue
                        and len(visited_urls) + len(queue) < MAX_PAGES * 3
                    ):

                        queue.append(link)

                time.sleep(REQUEST_DELAY)

            except PlaywrightTimeoutError:

                errors_data.append({
                    "URL": current_url,
                    "Error": "Page navigation timeout"
                })

                logging.error(
                    "Timeout: %s",
                    current_url
                )

            except Exception as error:

                errors_data.append({
                    "URL": current_url,
                    "Error": str(error)
                })

                logging.error(
                    "Failed: %s - %s",
                    current_url,
                    error
                )

        browser.close()


def export_data():

    pages_df = pd.DataFrame(pages_data)

    headings_df = pd.DataFrame(headings_data)

    links_df = pd.DataFrame(links_data)

    images_df = pd.DataFrame(images_data)

    errors_df = pd.DataFrame(errors_data)


    pages_df.to_csv(
        f"{OUTPUT_DIR}/pages.csv",
        index=False,
        encoding="utf-8-sig"
    )

    headings_df.to_csv(
        f"{OUTPUT_DIR}/headings.csv",
        index=False,
        encoding="utf-8-sig"
    )

    links_df.to_csv(
        f"{OUTPUT_DIR}/links.csv",
        index=False,
        encoding="utf-8-sig"
    )

    images_df.to_csv(
        f"{OUTPUT_DIR}/images.csv",
        index=False,
        encoding="utf-8-sig"
    )

    errors_df.to_csv(
        f"{OUTPUT_DIR}/errors.csv",
        index=False,
        encoding="utf-8-sig"
    )


    with pd.ExcelWriter(
        f"{OUTPUT_DIR}/priori_website_audit.xlsx",
        engine="openpyxl"
    ) as writer:

        pages_df.to_excel(
            writer,
            sheet_name="Pages",
            index=False
        )

        headings_df.to_excel(
            writer,
            sheet_name="Headings",
            index=False
        )

        links_df.to_excel(
            writer,
            sheet_name="Links",
            index=False
        )

        images_df.to_excel(
            writer,
            sheet_name="Images",
            index=False
        )

        errors_df.to_excel(
            writer,
            sheet_name="Errors",
            index=False
        )

    
    print("SCRAPING COMPLETED")
    

    print("Pages:", len(pages_df))
    print("Headings:", len(headings_df))
    print("Links:", len(links_df))
    print("Images:", len(images_df))
    print("Errors:", len(errors_df))

    print("\nOutput folder:", OUTPUT_DIR)

if __name__ == "__main__":

    print("Starting Priori website scraper...")

    crawl_website()

    export_data()
