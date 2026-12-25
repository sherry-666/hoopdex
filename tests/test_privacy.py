"""The privacy policy (privacy.py) and its server-rendered page."""

import re

from ballstats import privacy, seo

TEMPLATE = ('<!doctype html><html lang="en"><head><title>x</title><meta name="description" content="x" /></head>'
            '<body><div id="root"></div></body></html>')


def test_both_languages_have_the_same_sections():
    en, zh = privacy.policy("en"), privacy.policy("zh")
    assert len(en["sections"]) == len(zh["sections"])
    for a, b in zip(en["sections"], zh["sections"]):
        assert len(a.get("paragraphs", [])) == len(b.get("paragraphs", []))
        assert len(a.get("items", [])) == len(b.get("items", []))
        links = lambda s: sorted(m.group(2) for t in [*s.get("paragraphs", []), *(i["text"] for i in s.get("items", []))]
                                 for m in privacy.LINK.finditer(t))
        assert links(a) == links(b)


def test_required_adsense_disclosures_are_there():
    text = privacy.body_html("en")
    assert "Google Analytics" in text
    assert "Third-party vendors, including Google, use cookies to serve ads" in text
    assert f'href="{privacy.ADS_SETTINGS}"' in text
    assert f'href="{privacy.ABOUT_ADS}"' in text
    assert f'href="{privacy.PARTNER_SITES}"' in text


def test_contact(monkeypatch):
    monkeypatch.setattr(privacy, "CONTACT", "")
    assert privacy.policy("zh")["sections"][-1]["paragraphs"][0].endswith("联系方式待补充")
    monkeypatch.setattr(privacy, "CONTACT", "hello@example.com")
    assert '<a href="mailto:hello@example.com" rel="noopener">hello@example.com</a>' in privacy.body_html("en")


def test_links_and_escaping():
    assert privacy.to_html("a < b [x](https://e.com/?a=1&b=2) c") == \
        'a &lt; b <a href="https://e.com/?a=1&amp;b=2" rel="noopener">x</a> c'
    assert privacy.to_html("[x](javascript:alert(1))") == "[x](javascript:alert(1))"


def test_dates():
    assert privacy.policy("en")["effective"] == f"Effective {privacy.EFFECTIVE:%B} {privacy.EFFECTIVE.day}, {privacy.EFFECTIVE.year}"
    assert privacy.policy("zh")["effective"].startswith("生效日期：")


def test_server_rendered_page():
    for lang in ("en", "zh"):
        page = seo.privacy_page(lang)
        assert page.status == 200 and page.index and page.path == "/privacy"
        html = seo.render(TEMPLATE, page, lang, "https://hoopedia.xyz")
        assert '<link rel="canonical" href="https://hoopedia.xyz/privacy' in html
        assert "<h1>" + privacy.policy(lang)["title"] + "</h1>" in html
        assert '"@type": "WebPage"' in html
    assert re.search(r'href="https://hoopedia.xyz/privacy\?lang=zh"', seo.render(TEMPLATE, seo.privacy_page("en"), "en", "https://hoopedia.xyz"))


def test_in_sitemap_format():
    xml = seo.sitemap("https://hoopedia.xyz", [("/privacy", {}, privacy.EFFECTIVE.isoformat())])
    assert "<loc>https://hoopedia.xyz/privacy</loc>" in xml and "<loc>https://hoopedia.xyz/privacy?lang=zh</loc>" in xml
