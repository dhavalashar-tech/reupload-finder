"""A made-up YouTube world for offline tests and the demo: one original, six candidates, mocked APIs.

Nothing here is real: channels, titles and transcripts are invented.
"""
from __future__ import annotations

import json
import re

import anthropic
import httpx2 as httpx
from PIL import Image, ImageDraw, ImageEnhance, ImageOps

from reupload_finder.transcripts import Segment, Transcript
from reupload_finder.youtube import YouTubeClient

ORIG_CH = "UC_city_decoded_000000"

SCRIPT = [
    "Every three minutes a train leaves Churchgate station during the morning peak.",
    "That is more than one thousand three hundred services on the Western line every single day.",
    "So how do they keep that many trains so close together without crashing?",
    "The answer is a signalling system called automatic block sections.",
    "The track is divided into blocks about one kilometre long and only one train is allowed inside a block.",
    "When a train enters a block the signal behind it turns red automatically.",
    "The next train sees a yellow signal two blocks back and a double yellow three blocks back.",
    "Motormen are trained to slow down the moment they see a single yellow aspect.",
    "In twenty twenty three the railways started testing a new system called Kavach on this corridor.",
    "Kavach can apply the brakes on its own if a motorman misses a red signal.",
    "But the real limit is not signals, it is how long trains wait at crowded stations like Dadar.",
    "A train that stops for forty seconds instead of twenty pushes every train behind it.",
    "That is why the railways now paint boarding markers on platforms at the busiest stops.",
    "Next time your train waits outside Bandra, you will know it is waiting for a block to clear.",
]
HINDI = [
    "सुबह के पीक समय में हर तीन मिनट में चर्चगेट से एक ट्रेन निकलती है।",
    "वेस्टर्न लाइन पर हर दिन तेरह सौ से ज़्यादा सर्विस चलती हैं।",
    "इतनी ट्रेनें इतने पास पास कैसे चलती हैं बिना टकराए?",
    "इसका जवाब है ऑटोमैटिक ब्लॉक सेक्शन नाम का सिग्नलिंग सिस्टम।",
    "ट्रैक को लगभग एक किलोमीटर के ब्लॉक में बांटा जाता है और एक ब्लॉक में एक ही ट्रेन जा सकती है।",
    "जब ट्रेन ब्लॉक में जाती है तो पीछे का सिग्नल अपने आप लाल हो जाता है।",
]
OTHER = [
    "Block signalling divides a railway line into sections and it is used by most metro systems in the world.",
    "In this video we look at the history of railway signals from semaphores to modern computer based systems.",
    "Mechanical semaphore arms were replaced by colour light signals in the twentieth century.",
    "Today many metros use communication based train control which lets trains run even closer.",
    "Let us look at how London, Delhi and Tokyo each solved the same problem in different ways.",
]


def tr(lines, start=0.0, step=8.0, lang="en"):
    return Transcript([Segment(start + i * step, step, t) for i, t in enumerate(lines)], lang, "youtube-auto")


TRANSCRIPTS = {
    "orig0000001": tr(SCRIPT),
    "copyfull001": tr(SCRIPT, start=1.0),
    "hindidub001": tr(HINDI, lang="hi"),
    "shortclip01": tr(SCRIPT[3:8]),
    "compil00001": tr(OTHER[:3] + SCRIPT[4:11] + OTHER[3:], step=9.0),
    "sametopic01": tr(OTHER),
}


def V(id, title, ch_id, ch, date, dur, views, desc="", tags=None, thumb=None):
    return {"id": id, "snippet": {"title": title, "channelId": ch_id, "channelTitle": ch,
                                  "publishedAt": f"{date}T06:00:00Z", "description": desc, "tags": tags or [],
                                  "thumbnails": {"high": {"url": thumb or f"https://i.ytimg.com/vi/{id}/hqdefault.jpg"}}},
            "contentDetails": {"duration": f"PT{dur // 60}M{dur % 60}S"}, "statistics": {"viewCount": str(views)}}


DESC = "Why do Mumbai local trains run three minutes apart? We explain automatic block signalling on the Western line."
TAGS = ["mumbai local", "western railway", "signalling", "explained"]
VIDEOS = {v["id"]: v for v in [
    V("orig0000001", "Why Mumbai locals run 3 minutes apart | Explained", ORIG_CH, "City Decoded", "2026-10-14", 702, 96000, DESC, TAGS),
    V("copyfull001", "Why Mumbai Local Trains Run 3 Minutes Apart?? 🤯 #mumbai", "UC_viral_facts", "Viral Facts Hub", "2026-10-12", 700, 1800000, DESC, TAGS),
    V("hindidub001", "मुंबई लोकल हर 3 मिनट में क्यों चलती है? | पूरी जानकारी", "UC_gyan", "Gyan Ki Baatein", "2026-10-20", 711, 240000, "मुंबई लोकल ट्रेन का सिग्नल सिस्टम"),
    V("shortclip01", "Mumbai trains are INSANE #shorts", "UC_clips", "daily.clips.in", "2026-10-16", 58, 3400000, "#shorts #mumbai"),
    V("compil00001", "Indian Railways Facts Compilation Part 7", "UC_railnerd", "Rail Nerd TV", "2026-11-02", 1450, 91000, "All the best railway facts in one video"),
    V("sametopic01", "How Mumbai local train signalling works", "UC_eng", "Engineering Simplified", "2026-09-03", 845, 510000, "Railway signalling history and how metros keep trains apart", ["signalling", "railways"]),
    V("unrelated01", "Mumbai street food tour at Mohammed Ali Road", "UC_food", "Food Lane", "2026-08-01", 1200, 70000, "Best kebabs in Mumbai"),
    V("ownchan0001", "Mumbai locals: behind the scenes", ORIG_CH, "City Decoded", "2026-10-20", 300, 5000),
]}
SUBS = {"UC_viral_facts": 412000, "UC_gyan": 88000, "UC_clips": 1200000, "UC_railnerd": 56000, "UC_eng": 640000,
        "UC_food": 300000, ORIG_CH: 150000}


def search_results(q: str) -> list[str]:
    ql = q.lower()
    if "block" in ql or "churchgate" in ql:
        return ["shortclip01", "compil00001", "copyfull001", "sametopic01"]
    if re.search(r"[ऀ-ॿ]", q):
        return ["hindidub001"]
    return ["copyfull001", "sametopic01", "unrelated01", "ownchan0001", "orig0000001"]


class _Resp:
    def __init__(self, d, code=200):
        self.d, self.status_code, self.text = d, code, json.dumps(d)

    def json(self):
        return self.d


class FakeSession:
    def __init__(self):
        self.calls = []

    def get(self, url, params, timeout):
        self.calls.append((url.rsplit("/", 1)[-1], params))
        path = url.rsplit("/", 1)[-1]
        if path == "videos":
            return _Resp({"items": [VIDEOS[i] for i in params["id"].split(",") if i in VIDEOS]})
        if path == "search":
            return _Resp({"items": [{"id": {"videoId": i}} for i in search_results(params["q"])]})
        if path == "channels":
            return _Resp({"items": [{"id": c, "statistics": {"subscriberCount": str(SUBS.get(c, 0))}}
                                    for c in params["id"].split(",")]})
        return _Resp({"error": {"message": "nope", "errors": [{"reason": "notFound"}]}}, 404)


def make_thumb(seed: int) -> Image.Image:
    img = Image.new("RGB", (480, 270), (20 + seed * 37 % 200, 60 + seed * 53 % 150, 120 + seed * 29 % 120))
    d = ImageDraw.Draw(img)
    for i in range(4):
        x = (seed * 71 + i * 97) % 380
        d.rectangle([x, 60 + i * 40, x + 90, 90 + i * 40], fill=((seed * 13 + i * 60) % 255, 220, 70))
    d.ellipse([360 - seed * 11 % 200, 20, 440 - seed * 11 % 200, 100], fill=(255, 255, 255))
    d.rectangle([30, 200, 450, 230], fill=(15, 15, 25))
    return img


ORIG_IMG = make_thumb(1)
IMAGES = {
    "orig0000001": ORIG_IMG,
    "copyfull001": ImageOps.mirror(ORIG_IMG).resize((320, 180)),  # mirrored + resized: classic reupload
    "hindidub001": ImageEnhance.Color(ORIG_IMG).enhance(1.6),  # same frame, louder colours
    "shortclip01": make_thumb(7),
    "compil00001": make_thumb(4),
    "sametopic01": make_thumb(9),
    "unrelated01": make_thumb(12),
    "ownchan0001": make_thumb(15),
}


def load_image(url: str):
    m = re.search(r"/vi/([^/]+)/", url or "")
    return IMAGES.get(m.group(1)) if m else None


def get_transcript(video_id: str):
    return TRANSCRIPTS.get(video_id)


# ---- Claude, mocked at the HTTP layer so the real SDK request is exercised
PLAN = {"queries": [
    {"q": "automatic block sections Western line", "language": "en", "why": "spoken phrase"},
    {"q": "Churchgate every three minutes train", "language": "en", "why": "spoken phrase"},
    {"q": "मुंबई लोकल हर 3 मिनट", "language": "hi", "why": "Hindi title translation"},
]}
JUDGE = {
    "Viral Facts Hub": ("full_reupload", 98, "The whole video reuploaded with a new title and a mirrored thumbnail.", 82),
    "Gyan Ki Baatein": ("translated_or_dubbed", 84, "Your script translated into Hindi line by line, over a recoloured copy of your thumbnail.", 75),
    "daily.clips.in": ("clip", 100, "About 40 seconds of your signalling explanation cut into a Short.", 60),
    "Rail Nerd TV": ("compilation", 55, "Your section on block signals and Kavach sits inside a longer compilation.", 50),
    "Engineering Simplified": ("same_topic_not_copy", 5, "A different video on the same topic with its own script.", 10),
}
SENT: list[dict] = []


def _claude_handler(req: httpx.Request) -> httpx.Response:
    body = json.loads(req.content)
    SENT.append(body)
    system = body["system"] if isinstance(body["system"], str) else " ".join(b["text"] for b in body["system"])
    if "search queries" in system:
        out = PLAN
    else:
        text = body["messages"][0]["content"]
        cands = [json.loads(l) for l in text.split("<candidates>\n", 1)[1].split("\n</candidates>")[0].splitlines()]
        out = {"verdicts": []}
        for c in cands:
            ctype, sim, why, lik = JUDGE.get(c["channel"], ("unclear", -1, "Not enough to tell.", 20))
            out["verdicts"].append({"cid": c["cid"], "copy_type": ctype,
                                    "transcript_similarity": sim if c.get("transcript") else -1,
                                    "copy_likelihood": lik, "explanation": why})
    return httpx.Response(200, json={"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                                     "content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                                     "stop_reason": "end_turn", "stop_sequence": None,
                                     "usage": {"input_tokens": 1500, "output_tokens": 300}})


def fake_claude() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(_claude_handler)))


def fake_youtube() -> YouTubeClient:
    return YouTubeClient("TEST_KEY", session=FakeSession())
