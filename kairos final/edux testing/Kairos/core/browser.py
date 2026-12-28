import webbrowser
from urllib.parse import quote_plus


def search_and_open(query):
    url = f"https://duckduckgo.com/?q={quote_plus(query)}"
    webbrowser.open_new_tab(url)
    return url


def open_url(url):
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    webbrowser.open_new_tab(url)
    return url


def top_results(query, max_results=5):
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    try:
        with DDGS() as ddgs:
            return [(r["title"], r["href"]) for r in ddgs.text(query, max_results=max_results)]
    except Exception as e:
        return [("error", str(e))]