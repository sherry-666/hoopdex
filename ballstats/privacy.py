"""The privacy policy at /privacy: one text for the server-rendered page (seo.py) and the app (/api/privacy).

Keep it true to what the site does. When the site starts collecting something new (a form, an account, another
third-party script), say so here and move EFFECTIVE to the day the change goes live.

Text may hold links written as [words](https://...) or [words](mailto:...). Nothing else is markup.
"""

import datetime as dt
import html
import re

EFFECTIVE = dt.date(2026, 12, 25)
# Where visitors can reach the site about privacy. Empty until the owner chooses one; the page then says so.
CONTACT = ""

LINK = re.compile(r"\[([^\]]+)\]\(((?:https?://|mailto:)[^)\s]+)\)")

ADS_SETTINGS = "https://www.google.com/settings/ads"
ABOUT_ADS = "https://www.aboutads.info/choices/"
PARTNER_SITES = "https://policies.google.com/technologies/partner-sites"
GA_OPTOUT = "https://tools.google.com/dlpage/gaoptout"

_EN = {
    "title": "Privacy Policy",
    "description": "What Hoopedia collects when you visit, how it is used, and your choices: Google Analytics, "
                   "advertising cookies, notifications and how to opt out.",
    "intro": [
        "Hoopedia is an independent, fan-made NBA analytics site. This policy explains what information the site "
        "collects when you visit, how it is used and the choices you have.",
        "In short: you can use Hoopedia without an account, we never ask for your name or email address, and we "
        "don't sell personal information.",
    ],
    "sections": [
        {"h": "What we collect", "items": [
            ("Usage statistics.",
             "We use Google Analytics to understand how the site is used: which pages are viewed, how visitors arrive "
             "(for example from a search engine) and general device, browser and approximate location information. "
             "Google Analytics sets cookies in your browser to recognize returning visits. It shows us statistics, "
             "not your name or contact details."),
            ("Notifications, if you turn them on.",
             "Your browser gives us a push subscription: an address at your browser's push service and the keys "
             "needed to send to it. We keep it with the language you chose and the days a notification was sent, so "
             "that you get at most one a day. It holds no name or email address. Turning notifications off on the site "
             "deletes it right away; if you turn them off in your browser's settings instead, we delete it after "
             "delivery fails a few times."),
            ("Cheers.",
             "When you cheer for a player, we add one to that player's count and nothing else. Your IP address is "
             "held in memory for a short time to stop repeated taps, and is not saved."),
            ("Server logs.",
             "Like any website, our hosting provider, Railway, receives your IP address, the page you asked for, your "
             "browser type and the time with each request, and keeps standard logs to run and protect the service."),
            ("Settings on your device.",
             "The site remembers your light or dark theme, and whether you closed the notification prompt, in your "
             "browser's local storage. These stay on your device and are not sent to us."),
        ]},
        {"h": "Advertising", "p": [
            "Hoopedia may show ads served by Google AdSense.",
            "Third-party vendors, including Google, use cookies to serve ads based on your prior visits to this "
            "website or other websites. Google's use of advertising cookies enables it and its partners to serve ads "
            "to you based on your visit to this site and/or other sites on the Internet.",
            f"You may opt out of personalized advertising by visiting [Google's Ads Settings]({ADS_SETTINGS}). You can "
            f"also opt out of some third-party vendors' use of cookies for personalized advertising at "
            f"[www.aboutads.info]({ABOUT_ADS}).",
            f"Learn more about [how Google uses information from sites that use its services]({PARTNER_SITES}).",
        ]},
        {"h": "Other services your browser contacts", "p": [
            "Some parts of the site load directly from other services: Google Fonts (the site's fonts), Polymarket "
            "(prediction market prices on game pages) and ESPN (live scores). Like any website you visit, they "
            "receive your IP address and browser details, and their own privacy policies apply.",
        ]},
        {"h": "How we use information", "p": [
            "We use this information to run the site and send the notifications you asked for, to see which pages are "
            "useful and improve them, to keep the site secure and stop abuse, and to show ads that keep the site free.",
            "We don't sell personal information. We share it only with the service providers named in this policy, "
            "or when the law requires it.",
        ]},
        {"h": "Your choices", "items": [
            ("Cookies.", "You can block or delete cookies in your browser's settings. The site works without them."),
            ("Google Analytics.", f"You can install the [Google Analytics opt-out browser add-on]({GA_OPTOUT})."),
            ("Personalized ads.", f"You can turn them off at [Google's Ads Settings]({ADS_SETTINGS}) or "
                                  f"[www.aboutads.info]({ABOUT_ADS})."),
            ("Notifications.", "You can turn them off on the site or in your browser's settings at any time."),
        ]},
        {"h": "How long we keep it", "p": [
            "Google Analytics keeps data for the retention period set in our account, at most 14 months. A notification "
            "subscription is kept until you turn notifications off or delivery keeps failing. Our hosting provider "
            "keeps logs for a limited time.",
        ]},
        {"h": "Where it is processed", "p": [
            "Our hosting provider and Google may process this information in the United States and other countries.",
        ]},
        {"h": "Children", "p": [
            "Hoopedia is not directed at children under 13, and we don't knowingly collect personal information from them.",
        ]},
        {"h": "Your rights", "p": [
            "Depending on where you live, you may have the right to ask what personal information we hold about you and "
            "to have it corrected or deleted. Because we don't collect names or contact details, we usually can't link "
            "information to a person, but contact us and we will help where we can.",
        ]},
        {"h": "Changes to this policy", "p": [
            "If we change this policy, we will update this page and the effective date at the top.",
        ]},
        {"h": "Contact", "p": ["Questions about this policy: {contact}"]},
    ],
    "effective": "Effective {date}",
    "no_contact": "contact details to be added",
}

_ZH = {
    "title": "隐私政策",
    "description": "Hoopedia 在你访问时收集哪些信息、如何使用，以及你可以怎么选择：Google Analytics、广告 Cookie、通知和退出方式。",
    "intro": [
        "Hoopedia 是一个独立的球迷自制 NBA 数据网站。本政策说明你访问本站时我们收集哪些信息、如何使用，以及你可以做哪些选择。",
        "简单来说：使用 Hoopedia 不需要注册账号，我们从不要求你提供姓名或电子邮箱，也不出售个人信息。",
    ],
    "sections": [
        {"h": "我们收集什么", "items": [
            ("访问统计。",
             "我们使用 Google Analytics 了解网站的使用情况：浏览了哪些页面、访客从哪里来（比如搜索引擎），以及大致的设备、"
             "浏览器和地区信息。Google Analytics 会在你的浏览器中设置 Cookie，用来识别再次访问。它给我们看的是统计数字，"
             "不是你的姓名或联系方式。"),
            ("通知（如果你开启）。",
             "你的浏览器会给我们一个推送订阅：浏览器推送服务上的一个地址，以及向它发送通知所需的密钥。我们把它和你选的语言、"
             "发过通知的日期存在一起，确保每天最多一条。其中不含姓名或邮箱。在网站上关闭通知会立即删除它；如果你是在浏览器设置里关闭的，"
             "发送失败几次后我们会删除它。"),
            ("点赞。",
             "你给球员点赞时，我们只给这名球员的计数加一。你的 IP 地址会在内存中短暂保留，用来防止连续点击，不会被保存。"),
            ("服务器日志。",
             "和所有网站一样，我们的托管服务商 Railway 在每次请求时会收到你的 IP 地址、访问的页面、浏览器类型和时间，"
             "并保留常规日志，用于运行和保护服务。"),
            ("你设备上的设置。",
             "网站会在浏览器的本地存储里记住你选的浅色或深色主题，以及你是否关掉了通知提示。这些只留在你的设备上，不会发给我们。"),
        ]},
        {"h": "广告", "p": [
            "Hoopedia 可能会展示由 Google AdSense 投放的广告。",
            "包括 Google 在内的第三方供应商会使用 Cookie，根据你以前访问本站或其他网站的情况投放广告。Google 使用广告 Cookie，"
            "使其及其合作伙伴能够根据你访问本站和/或互联网上其他网站的情况向你投放广告。",
            f"你可以前往 [Google 广告设置]({ADS_SETTINGS})停用个性化广告，也可以在 [www.aboutads.info]({ABOUT_ADS}) "
            "停用部分第三方供应商将 Cookie 用于个性化广告。",
            f"了解 [Google 如何使用来自使用其服务的网站的信息]({PARTNER_SITES})。",
        ]},
        {"h": "你的浏览器会连接的其他服务", "p": [
            "网站的部分内容直接从其他服务加载：Google Fonts（网站字体）、Polymarket（比赛页上的预测市场价格）和 ESPN（实时比分）。"
            "和访问任何网站一样，它们会收到你的 IP 地址和浏览器信息，并适用各自的隐私政策。",
        ]},
        {"h": "我们如何使用这些信息", "p": [
            "我们用这些信息来运行网站、发送你要求的通知，了解哪些页面有用并加以改进，保障网站安全、防止滥用，以及展示让网站保持免费的广告。",
            "我们不出售个人信息。只与本政策中提到的服务商共享，或在法律要求时提供。",
        ]},
        {"h": "你的选择", "items": [
            ("Cookie。", "你可以在浏览器设置中阻止或删除 Cookie，不影响使用网站。"),
            ("Google Analytics。", f"你可以安装 [Google Analytics 停用浏览器插件]({GA_OPTOUT})。"),
            ("个性化广告。", f"你可以在 [Google 广告设置]({ADS_SETTINGS})或 [www.aboutads.info]({ABOUT_ADS}) 关闭。"),
            ("通知。", "你随时可以在网站上或浏览器设置里关闭。"),
        ]},
        {"h": "保留多久", "p": [
            "Google Analytics 按我们账号中设定的保留期限保存数据，最长 14 个月。通知订阅会保留到你关闭通知或持续发送失败为止。"
            "托管服务商的日志只保留有限的时间。",
        ]},
        {"h": "在哪里处理", "p": [
            "我们的托管服务商和 Google 可能在美国及其他国家处理这些信息。",
        ]},
        {"h": "儿童", "p": [
            "Hoopedia 不面向 13 岁以下的儿童，我们也不会在知情的情况下收集他们的个人信息。",
        ]},
        {"h": "你的权利", "p": [
            "根据你所在地区的法律，你可能有权询问我们持有你的哪些个人信息，并要求更正或删除。由于我们不收集姓名或联系方式，"
            "通常无法把信息对应到具体的人，但你可以联系我们，我们会尽力协助。",
        ]},
        {"h": "政策变更", "p": [
            "如果本政策有变化，我们会更新本页和顶部的生效日期。",
        ]},
        {"h": "联系我们", "p": ["有关本政策的问题：{contact}"]},
    ],
    "effective": "生效日期：{date}",
    "no_contact": "联系方式待补充",
}

POLICY = {"en": _EN, "zh": _ZH}


def _date(day: dt.date, lang: str) -> str:
    return f"{day.year} 年 {day.month} 月 {day.day} 日" if lang == "zh" else f"{day:%B} {day.day}, {day.year}"


def _contact(lang: str) -> str:
    c = CONTACT.strip()
    if not c:
        return POLICY[lang]["no_contact"]
    return f"[{c}](mailto:{c})" if "@" in c and not c.startswith(("http://", "https://")) else c


def policy(lang: str) -> dict:
    """The policy in one language, ready to show: links still as [words](url), the contact and the date filled in."""
    src = POLICY["zh" if lang == "zh" else "en"]
    contact = _contact(lang)
    sections = []
    for s in src["sections"]:
        out = {"heading": s["h"]}
        if "p" in s:
            out["paragraphs"] = [p.replace("{contact}", contact) for p in s["p"]]
        if "items" in s:
            out["items"] = [{"label": label, "text": text} for label, text in s["items"]]
        sections.append(out)
    return {"title": src["title"], "description": src["description"], "effective_date": EFFECTIVE.isoformat(),
            "effective": src["effective"].replace("{date}", _date(EFFECTIVE, lang)), "intro": list(src["intro"]),
            "sections": sections}


def to_html(text: str) -> str:
    """Escaped text with its [words](url) links as anchors."""
    out, last = [], 0
    for m in LINK.finditer(text):
        out.append(html.escape(text[last:m.start()]))
        out.append(f'<a href="{html.escape(m.group(2))}" rel="noopener">{html.escape(m.group(1))}</a>')
        last = m.end()
    out.append(html.escape(text[last:]))
    return "".join(out)


def body_html(lang: str) -> str:
    d = policy(lang)
    parts = [f"<h1>{html.escape(d['title'])}</h1>", f"<p>{html.escape(d['effective'])}</p>"]
    parts += [f"<p>{to_html(p)}</p>" for p in d["intro"]]
    for s in d["sections"]:
        parts.append(f"<h2>{html.escape(s['heading'])}</h2>")
        if s.get("items"):
            parts.append("<ul>" + "".join(f"<li><strong>{html.escape(i['label'])}</strong> {to_html(i['text'])}</li>"
                                          for i in s["items"]) + "</ul>")
        parts += [f"<p>{to_html(p)}</p>" for p in s.get("paragraphs", [])]
    return "".join(parts)
