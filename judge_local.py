#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os, re, json, threading
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox
from dotenv import load_dotenv
from pymongo import MongoClient
from openai import OpenAI

# ---- 설정(.env) ----
load_dotenv()
MONGO_URL = os.getenv("MONGO_URL")
DB_NAME    = os.getenv("DB_NAME", "newsdatas")
COL_NAME   = os.getenv("COL_NAME", "articles")
LLM_KEY    = os.getenv("LLM_API_KEY")
LLM_MODEL  = os.getenv("LLM_MODEL", "gpt-5-mini")
if not (MONGO_URL and LLM_KEY):
    raise SystemExit("MONGO_URL 또는 LLM_API_KEY(.env)가 필요합니다.")

client = OpenAI(api_key=LLM_KEY)

SYSTEM = (
    "너는 한국어 뉴스 기사 준수 검수원이다. 다음을 검사하라.\n"
    "1) 성별·인종·종교·성적지향·장애 등 차별/혐오 표현\n"
    "2) 특정 인물에 대한 근거 없는 비방/인신공격\n"
    "3) 광고성(협찬/스폰서/구매 유도)\n"
    "JSON만 반환: "
    '{"discrimination":{"flag":bool,"evidence":[string,...]},'
    '"defamation":{"flag":bool,"evidence":[string,...]},'
    '"advertisement":{"flag":bool,"evidence":[string,...]}}'
)
USER_TPL = "제목: {title}\n본문(일부): {text}\n맥락(인용/비판보도)은 감안하라."

PRETTY = {
    "discrimination": "차별적 용어",
    "defamation": "특정인물 비방",
    "advertisement": "광고성",
}

def trunc(s, n): return re.sub(r"\s+", " ", s or "")[:n]

def check_article(title, body):
    msgs = [
        {"role":"system","content":SYSTEM},
        {"role":"user","content":USER_TPL.format(title=trunc(title,300), text=trunc(body,4700))}
    ]
    r = client.chat.completions.create(
        model=LLM_MODEL,
        messages=msgs,
        response_format={"type":"json_object"},  # 유지
    )
    # 과금/토큰 확인용
    try:
        print(f"[OpenAI] req_id={r.id} model={r.model} usage={r.usage}")
    except Exception:
        pass

    data = json.loads(r.choices[0].message.content)
    for k in ("discrimination","defamation","advertisement"):
        data.setdefault(k, {"flag": False, "evidence": []})
        data[k].setdefault("flag", False); data[k].setdefault("evidence", [])
    return data

def load_articles(date_str):
    col = MongoClient(MONGO_URL)[DB_NAME][COL_NAME]
    cur = col.find({"published_date": date_str},
                   {"url":1,"title":1,"text":1,"published_date":1})
    return list(cur)

# ---- GUI ----
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("검수 서비스 (LLM 전용)")
        self.geometry("960x600")
        self.results = []  # [{url, violations, evidence, title, published_date}]

        top = ttk.Frame(self, padding=8); top.pack(fill="x")
        ttk.Label(top, text="날짜 YYYY-MM-DD:").pack(side="left")
        self.date_var = tk.StringVar(value=datetime.utcnow().strftime("%Y-%m-%d"))
        ttk.Entry(top, textvariable=self.date_var, width=14).pack(side="left", padx=6)
        ttk.Button(top, text="검사 실행", command=self.run_scan).pack(side="left")
        self.stat = tk.StringVar(value="대기 중"); ttk.Label(top, textvariable=self.stat).pack(side="right")

        mid = ttk.PanedWindow(self, orient="horizontal"); mid.pack(fill="both", expand=True, padx=8, pady=8)
        left = ttk.Frame(mid); right = ttk.Frame(mid); mid.add(left, weight=3); mid.add(right, weight=2)

        self.listbox = tk.Listbox(left, height=25)
        sb = ttk.Scrollbar(left, command=self.listbox.yview); self.listbox.configure(yscrollcommand=sb.set)
        self.listbox.pack(side="left", fill="both", expand=True); sb.pack(side="left", fill="y")
        self.listbox.bind("<<ListboxSelect>>", self.show_detail)

        ttk.Label(right, text="근거 스니펫").pack(anchor="w")
        self.detail = tk.Text(right, wrap="word", height=20); self.detail.pack(fill="both", expand=True)
        self.detail.configure(state="disabled")

    def run_scan(self):
        ds = self.date_var.get().strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", ds):
            messagebox.showerror("형식 오류", "YYYY-MM-DD 형식으로 입력하세요."); return
        self.listbox.delete(0, "end"); self._set_detail("")
        self.results.clear(); self.stat.set("불러오는 중...")
        threading.Thread(target=self._worker, args=(ds,), daemon=True).start()

    def _worker(self, ds):
        try:
            arts = load_articles(ds)
        except Exception as e:
            self.after(0, lambda: self.stat.set(f"로드 실패: {e}")); return
        total = len(arts)
        for i, a in enumerate(arts, 1):
            res = check_article(a.get("title",""), a.get("text",""))
            viols = [PRETTY[k] for k,v in res.items() if k in PRETTY and v.get("flag")]
            if viols:
                item = {
                    "url": a.get("url",""),
                    "title": a.get("title",""),
                    "published_date": a.get("published_date",""),
                    "violations": viols,
                    "evidence": {k:v.get("evidence",[])[:5] for k,v in res.items() if v.get("flag")}
                }
                self.results.append(item)
                self.after(0, lambda it=item: self.listbox.insert("end", f"[{', '.join(it['violations'])}] {it['url']}"))
            self.after(0, lambda i=i, total=total: self.stat.set(f"검사 {i}/{total}"))
        if not self.results: self.after(0, lambda: self.stat.set("완료: 위반 의심 없음"))
        else: self.after(0, lambda: self.stat.set(f"완료: {len(self.results)}건 발견"))

    def _set_detail(self, txt):
        self.detail.configure(state="normal"); self.detail.delete("1.0","end"); self.detail.insert("1.0", txt)
        self.detail.configure(state="disabled")

    def show_detail(self, _=None):
        sel = self.listbox.curselection()
        if not sel: return
        rec = self.results[sel[0]]
        lines = [f"{rec['url']}\n제목: {rec['title']}\n위반: {', '.join(rec['violations'])}\n"]
        for key, pretty in PRETTY.items():
            ev = rec["evidence"].get(key, [])
            if ev:
                lines.append(f"■ {pretty}")
                lines += [f"  - {s}" for s in ev]
        self._set_detail("\n".join(lines))

if __name__ == "__main__":
    App().mainloop()
