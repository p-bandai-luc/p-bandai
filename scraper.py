import json
import random
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from playwright.sync_api import sync_playwright

TARGET_URL = "https://p-bandai.jp/chara/c0010/?q=&q2=&C1=c0010&C2=S0004%2CS0075&C3=&C4=&C5=&C6=&C7=&C8=&p=&c=60&sort=1&exact_dictionary_list=&page=1&search_on_flg=1&select_sc=&op_sf=0&op_cate=&op_cname=&op_ckana="
ITEM_LIMIT = 15
MAX_LIST_RETRIES = 3
MAX_ORDER_RETRIES = 1
EMPTY_HTML_THRESHOLD = 500


def get_order_no_and_max(page):
    order_no = ""
    max_val = None

    orderno_list = page.evaluate("typeof orderno_list !== 'undefined' ? orderno_list : null")
    if orderno_list and isinstance(orderno_list, dict):
        order_no = orderno_list.get("0000000000", "") or ""

    options = page.eval_on_selector_all("#unit option", "elements => elements.map(e => e.value)")
    valid_qtys = [int(val) for val in options if val.isdigit() and int(val) > 0]
    if valid_qtys:
        max_val = max(valid_qtys)

    return order_no, max_val


def log_page_html_state(page, tag=""):
    try:
        html = page.content()
        head = repr(html[:200])
        print(f"  [{tag}] html_len={len(html)} head={head}")
        return len(html)
    except Exception as e:
        print(f"  [{tag}] content error: {e}")
        return 0


def load_list_items(context, page, list_url, max_retries=MAX_LIST_RETRIES):
    for attempt in range(1, max_retries + 1):
        try:
            print(f"Accessing list URL (attempt {attempt}/{max_retries}): {list_url}")
            if attempt > 1:
                context.clear_cookies()
                page.wait_for_timeout(random.randint(4000, 7000))

            page.goto(list_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(5000)

            try:
                page.wait_for_function(
                    "() => typeof ga_items !== 'undefined' && Array.isArray(ga_items) && ga_items.length > 0",
                    timeout=10000,
                )
            except Exception:
                pass

            ga_items = page.evaluate("typeof ga_items !== 'undefined' ? ga_items : null")
            print(
                f"  [list] url={page.url} title={page.title()} "
                f"ga_items_len={len(ga_items) if isinstance(ga_items, list) else 0}"
            )
            log_page_html_state(page, f"list attempt={attempt}")

            if isinstance(ga_items, list) and len(ga_items) > 0:
                return ga_items
        except Exception as e:
            print(f"  [list] attempt {attempt} error: {e}")

    return None


def open_item_from_list_or_goto(page, list_url, item_url):
    path_part = item_url.replace("https://p-bandai.jp", "")
    if path_part:
        link = page.locator(f'a[href*="{path_part}"]').first
        if link.count() > 0:
            try:
                link.scroll_into_view_if_needed(timeout=5000)
                page.wait_for_timeout(random.randint(500, 1200))
                link.click(timeout=15000)
                page.wait_for_load_state("domcontentloaded", timeout=30000)
                return "click"
            except Exception:
                pass

    page.goto(item_url, referer=list_url, wait_until="domcontentloaded", timeout=30000)
    return "goto"


def return_to_list(page, list_url):
    page.goto(list_url, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_timeout(3500)


def main():
    scraped_data = []
    jst = timezone(timedelta(hours=+9), "JST")
    now_str = datetime.now(jst).strftime("%Y-%m-%d %H:%M")
    consecutive_empty = 0

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--start-maximized",
            ],
        )

        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            viewport={"width": 1280, "height": 900},
            locale="ja-JP",
            java_script_enabled=True,
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        page = context.new_page()

        page.on(
            "response",
            lambda res: print(f"  [RES] {res.status} {res.url}")
            if res.status >= 400 and "p-bandai.jp" in res.url
            else None,
        )
        page.on(
            "requestfailed",
            lambda req: print(f"  [FAIL] {req.url} {req.failure}")
            if not req.url.startswith("chrome-extension://")
            else None,
        )

        try:
            ga_items = load_list_items(context, page, TARGET_URL, MAX_LIST_RETRIES)

            if ga_items and isinstance(ga_items, list):
                target_items = ga_items[:ITEM_LIMIT]
                total_items = len(target_items)
                print(f"Found {len(ga_items)} items total. Processing top {total_items} items...")

                for index, item in enumerate(target_items, 1):
                    raw_name = item.get("item_name", "")
                    clean_name = re.sub(r"^\d+_", "", raw_name)
                    item_url = item.get("item_category5", "")

                    price_val = item.get("price", "")
                    price_str = f"¥{int(price_val):,}" if str(price_val).isdigit() else price_val

                    order_no = ""
                    max_val = 1

                    if item_url:
                        print(f"[{index}/{total_items}] Processing: {clean_name}")
                        try:
                            sleep_sec = random.uniform(12.0, 20.0)
                            print(f"  Waiting {sleep_sec:.1f}s...")
                            page.wait_for_timeout(int(sleep_sec * 1000))

                            mode = open_item_from_list_or_goto(page, TARGET_URL, item_url)
                            page.wait_for_timeout(8000)

                            print(f"  mode={mode} url={page.url} title={page.title()}")
                            html_len = log_page_html_state(page, "init")

                            if html_len >= EMPTY_HTML_THRESHOLD:
                                page.evaluate("window.scrollBy(0, 400)")
                                page.wait_for_timeout(1500)
                                order_no, detected_max = get_order_no_and_max(page)
                                if detected_max is not None:
                                    max_val = detected_max

                            for retry in range(1, MAX_ORDER_RETRIES + 1):
                                if order_no:
                                    break
                                print(f"  orderno empty. Retry {retry}/{MAX_ORDER_RETRIES} via list...")
                                return_to_list(page, TARGET_URL)
                                page.wait_for_timeout(random.randint(6000, 10000))

                                retry_mode = open_item_from_list_or_goto(page, TARGET_URL, item_url)
                                page.wait_for_timeout(8000)
                                print(f"  retry={retry} mode={retry_mode} url={page.url} title={page.title()}")
                                html_len = log_page_html_state(page, f"retry={retry}")

                                if html_len >= EMPTY_HTML_THRESHOLD:
                                    page.evaluate("window.scrollBy(0, 400)")
                                    page.wait_for_timeout(1500)
                                    retry_order_no, retry_max = get_order_no_and_max(page)
                                    if retry_order_no:
                                        order_no = retry_order_no
                                    if retry_max is not None and retry_max > max_val:
                                        max_val = retry_max

                            if html_len < EMPTY_HTML_THRESHOLD:
                                consecutive_empty += 1
                            else:
                                consecutive_empty = 0

                            print(f"orderno:{order_no} max:{max_val}")

                            if consecutive_empty >= 3:
                                print("  3 consecutive empty detail pages. Cooling down 60s...")
                                page.wait_for_timeout(60000)
                                consecutive_empty = 0

                            return_to_list(page, TARGET_URL)

                        except Exception as e:
                            print(f"  Error fetching detail page: {e}")
                            try:
                                page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=30000)
                                page.wait_for_timeout(3000)
                            except Exception:
                                pass

                    scraped_data.append({
                        "title": clean_name,
                        "price": price_str,
                        "item_url": item_url,
                        "orderNo": order_no,
                        "max": max_val,
                        "date": now_str,
                    })
            else:
                print("ga_items is not defined after retries.")

        except Exception as e:
            print(f"Error: {e}")
        finally:
            browser.close()

    output_dir = Path("data")
    output_dir.mkdir(exist_ok=True)
    with open(output_dir / "data.json", "w", encoding="utf-8") as f:
        json.dump(scraped_data, f, ensure_ascii=False, indent=2)

    print(f"Saved {len(scraped_data)} items to data.json")


if __name__ == "__main__":
    main()
