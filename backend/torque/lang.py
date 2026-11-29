"""
Multilingual replies: answer people in the language they used.

detect()      -> "en" | "hi" (Devanagari Hindi) | "hinglish" (Hindi in Latin letters)
normalize()   -> maps common Devanagari words to the Hinglish keywords the intake rules understand
reply()       -> a short confirmation in the same language: Claude when available, templates otherwise
"""
from __future__ import annotations

import re

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
HINGLISH_WORDS = {
    "hai", "hain", "nahi", "nahin", "kya", "kab", "kaise", "kitna", "kitne", "mera", "meri", "mere", "gaadi",
    "gadi", "ho", "hoga", "hogi", "gaya", "gayi", "aaya", "aayi", "aa", "raha", "rahi", "ja", "jaa", "aadha",
    "ghanta", "ghante", "wapas", "chahiye", "bhi", "karo", "kar", "diya", "bhai", "abhi", "thoda", "haan",
    "accha", "achha", "theek", "thik", "pe", "mein", "ka", "ki", "ke", "se", "ko", "kal", "aaj", "khatam",
    "dedh", "kaam", "kyun", "batao", "bata",
}

# Devanagari -> keywords the rule-based intake already understands (used when Claude is off)
DEV_MAP = [
    # longer phrases first: they contain shorter ones listed below
    ("ब्रेक पेडल", "brake pedal"), ("आगे", "aage"), ("नई गाड़ी", "nayi gaadi"), ("नयी गाड़ी", "nayi gaadi"),
    ("टायर", "tyre"), ("पंचर", "puncture"), ("एसी", "ac "), ("ठंडा", "cooling"), ("इंजन", "engine"),
    ("आधा घंटा", "aadha ghanta"), ("एक घंटा", "ek ghanta"), ("डेढ़ घंटा", "dedh ghanta"), ("दो घंटे", "do ghante"),
    ("मिनट", " min"), ("घंटे", " ghante"), ("घंटा", " ghanta"),
    ("नहीं है", "nahi hai"), ("नहीं आया", "nahi aaya"), ("नहीं आई", "nahi aayi"), ("नहीं", "nahi"),
    ("पार्ट", "part"), ("पुर्जा", "part"), ("पंप", "pump"), ("वाटर पंप", "water pump"), ("गैसकेट", "gasket"),
    ("ब्रेक पैड", "brake pad"), ("ब्रेक", "brake"), ("बैटरी", "battery"), ("फिल्टर", "filter"),
    ("रोड टेस्ट", "road test"), ("जा रहा", "ja raha"), ("जा रही", "ja raha"), ("बाहर", "bahar"), ("ब्रेक पे", "break"),
    ("हो गया", "ho gaya"), ("हो गई", "ho gaya"), ("खत्म", "khatam"), ("वापस", "wapas"), ("आ गया", "aa gaya"),
    ("आ गई", "aa gaya"), ("भी चाहिए", "bhi chahiye"), ("ज़रूरी", "extra"), ("खराब", "faulty"), ("फेल", "failed"),
    ("धुआं", "smoke"), ("आग", "fire"), ("स्टीयरिंग", "steering"), ("लेट", "late"), ("देर", "delay"),
    ("अरुण", "arun"), ("सुरेश", "suresh"), ("दीपा", "deepa"), ("राहुल", "rahul"), ("मनोज", "manoj"), ("अमित", "amit"), ("इमरान", "imran"), ("संजय", "sanjay"),
    ("रवि", "ravi"), ("मीना", "meena"), ("किरण", "kiran"), ("अनिल", "anil"), ("पूजा", "pooja"),
    ("विक्रम", "vikram"), ("रोहित", "rohit"), ("स्विफ्ट", "swift"), ("बलेनो", "baleno"), ("क्रेटा", "creta"),
    ("नेक्सॉन", "nexon"), ("ब्रेज़ा", "brezza"), ("डिज़ायर", "dzire"),
]


def detect(text: str) -> str:
    if not text:
        return "en"
    if DEVANAGARI.search(text):
        return "hi"
    words = re.findall(r"[a-zA-Z]+", text.lower())
    if not words:
        return "en"
    hits = sum(1 for w in words if w in HINGLISH_WORDS)
    return "hinglish" if hits >= 2 or (hits >= 1 and len(words) <= 4) else "en"


def normalize(text: str) -> str:
    out = text
    for dev, lat in DEV_MAP:
        out = out.replace(dev, lat)
    return out


# ------------------------------------------------------------------ reply templates
T = {
    "part_delay": {
        "en": "Got it. {part} is missing for the {car}. I've ordered it from {source} (arrives {eta}) and re-planned the day.",
        "hinglish": "Theek hai. {car} ka {part} nahi hai. {source} se mangwa liya hai ({eta} tak aayega), plan update ho gaya.",
        "hi": "ठीक है। {car} का {part} नहीं है। {source} से मंगवा लिया है ({eta} तक आएगा), प्लान अपडेट हो गया।",
    },
    "away": {
        "en": "Okay, you're marked away until {until}. Your job is paused and the plan is updated.",
        "hinglish": "Theek hai, aap {until} tak away ho. Aapka kaam pause kar diya, plan update ho gaya.",
        "hi": "ठीक है, आप {until} तक बाहर हैं। आपका काम रोक दिया है, प्लान अपडेट हो गया।",
    },
    "back": {
        "en": "Welcome back! Next for you: {next}.",
        "hinglish": "Welcome back! Aapka agla kaam: {next}.",
        "hi": "वापसी पर स्वागत है! आपका अगला काम: {next}।",
    },
    "done": {
        "en": "Marked done. Next for you: {next}.",
        "hinglish": "Ho gaya mark. Aapka agla kaam: {next}.",
        "hi": "काम पूरा दर्ज हो गया। आपका अगला काम: {next}।",
    },
    "extra": {
        "en": "I've asked {customer} to approve it. Carry on with other work; the bay isn't held while they decide.",
        "hinglish": "{customer} se approval maang liya hai. Tab tak dusra kaam karo, bay hold nahi hoga.",
        "hi": "{customer} से मंज़ूरी माँग ली है। तब तक दूसरा काम करें, बे रोका नहीं जाएगा।",
    },
    "need_approval": {
        "en": "Several cars move, so the manager will approve the new plan first.",
        "hinglish": "Kai gaadiyan hil rahi hain, isliye naya plan pehle manager approve karega.",
        "hi": "कई गाड़ियाँ खिसक रही हैं, इसलिए नया प्लान पहले मैनेजर मंज़ूर करेंगे।",
    },
    "waiting_step": {
        "en": "waiting for the next step", "hinglish": "agle step ka intezaar", "hi": "अगले काम का इंतज़ार",
    },
    "unknown": {
        "en": "Sorry, I didn't understand. Try: 'part missing', 'going for road test, 30 min', or 'done'.",
        "hinglish": "Samajh nahi aaya. Aise bolo: 'part nahi hai', 'road test pe ja raha hoon, aadha ghanta', ya 'ho gaya'.",
        "hi": "समझ नहीं आया। ऐसे बोलें: 'पार्ट नहीं है', 'रोड टेस्ट पे जा रहा हूँ, आधा घंटा', या 'हो गया'।",
    },
    "failed": {
        "en": "I couldn't do that right now: {why}",
        "hinglish": "Abhi ye nahi ho paaya: {why}",
        "hi": "अभी यह नहीं हो पाया: {why}",
    },
    "eta": {
        "en": "Your {car} will be ready by {eta}. Right now: {step}.",
        "hinglish": "Aapki {car} {eta} tak ready ho jayegi. Abhi: {step}.",
        "hi": "आपकी {car} {eta} तक तैयार हो जाएगी। अभी: {step}।",
    },
    "eta_done": {
        "en": "Your {car} is ready for pickup.",
        "hinglish": "Aapki {car} pickup ke liye ready hai.",
        "hi": "आपकी {car} पिकअप के लिए तैयार है।",
    },
    "approved": {
        "en": "Thanks! We'll do it. New ready time: {eta}.",
        "hinglish": "Shukriya! Kaam kar denge. Naya ready time: {eta}.",
        "hi": "धन्यवाद! काम कर देंगे। नया तैयार होने का समय: {eta}।",
    },
    "declined": {
        "en": "No problem, we'll skip it. Ready by {eta}.",
        "hinglish": "Koi baat nahi, nahi karenge. {eta} tak ready.",
        "hi": "कोई बात नहीं, नहीं करेंगे। {eta} तक तैयार।",
    },
    "customer_other": {
        "en": "Thanks for your message. The service team has been told and will reply soon.",
        "hinglish": "Message ke liye shukriya. Service team ko bata diya hai, jaldi reply karenge.",
        "hi": "संदेश के लिए धन्यवाद। सर्विस टीम को बता दिया है, जल्दी जवाब देंगे।",
    },
}


def template(key: str, lang: str, **kw) -> str:
    t = T[key].get(lang) or T[key]["en"]
    try:
        return t.format(**kw)
    except KeyError:
        return T[key]["en"].format(**{k: kw.get(k, "") for k in kw})


def reply(llm, key: str, lang: str, user_text: str = "", also: str | None = None, **facts) -> str:
    """Short answer in the user's language. Claude rewrites the template naturally if it's on;
    the template (which already holds every fact) is the fallback, so facts never change.
    also: a second template key appended (e.g. "need_approval")."""
    base = template(key, lang, **facts)
    if also:
        base = base + " " + template(also, lang)
    if not (llm and getattr(llm, "enabled", False)):
        return base
    style = {"hi": "Hindi in Devanagari script", "hinglish": "Hinglish (Hindi written in English letters)",
             "en": "simple English"}[lang]
    out = llm.text(system=("You reply to staff and customers of an Indian car workshop. Reply in " + style +
                           ", matching the person's own language. One or two short sentences. Keep every name, "
                           "time, price and fact from the draft exactly; add nothing new. No emojis."),
                   user=f"Person said: {user_text}\nDraft reply: {base}", max_tokens=120)
    return out.strip() if out else base
