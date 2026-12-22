#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["markdown>=3.5", "pygments>=2.17"]
# ///
# build_site.py - turn this repository into a plain static website.
#
#   uv run tools/build_site.py            writes _site/
#
# The site is the repository shown as a directory listing, the way an old FTP
# or Apache server shows a folder. Every directory becomes a page: the listing
# of its files on top, its README rendered underneath. Every file can be viewed
# and downloaded. What you browse is what you get if you clone the repository.
#
# Three extras in README files:  ==words==  gives a yellow highlight, a fenced
# block marked `pseudocode` is set as textbook pseudocode, and a fenced block
# marked `flowchart` is drawn as a flowchart (see "flowcharts" below).

import datetime
import functools
import html
import json
import os
import posixpath
import re
import shutil
import subprocess
from pathlib import Path

import markdown
from pygments import lex
from pygments.lexers import get_lexer_by_name
from pygments.token import Token
from run_tests import source_hash  # the hash VERIFIED records, so the site can tell a run on older code

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "_site"
# The address the site is published at: used for canonical links, the sitemap and structured data.
BASE_URL = os.environ.get("SITE_BASE_URL", "https://llm-functions.shreyanbasuray.com").rstrip("/")
PERSON_ID = "https://shreyanbasuray.com/#person"
PERSON = {"@type": "Person", "@id": PERSON_ID, "name": "Shreyan Basu Ray", "url": "https://shreyanbasuray.com/",
          "sameAs": ["https://x.com/shreyanbr", "https://ml-questions.shreyanbasuray.com/"]}
INDEXED = []  # (url, date) of every page a search engine should list; becomes sitemap.xml
OUT = ROOT / ".build" / ("site-%d" % os.getpid())  # built here, then moved into place in one step

SITE_TITLE = "LLM Functions"
# Short enough not to be cut in browser tabs and link cards.
HOME_TITLE = SITE_TITLE + ": tested building blocks for agents and chatbots"
TAGLINE = ("Tested building blocks for AI coding agents and chatbots that run on your own model. Copy one function, "
           "or build a full tool from many. Each has a flowchart, pseudocode and code in Python, TypeScript and Rust, "
           "tested on real local models.")
TITLE_HTML = '<span class="b">LLM</span><span class="gap"> </span><span class="b">F</span>UNCTIONS'
AUTHOR_HTML = ('by <a href="https://shreyanbasuray.com">Shreyan Basu Ray</a> '
               '(<a href="https://x.com/shreyanbr">@shreyanbr</a> on X)')
DISCLAIMER = (
    "Independent reference code. This is not the source code of Claude Code, Codex CLI or any other product "
    "named here, it does not claim to match how they work inside, and it is not affiliated with or endorsed by "
    "their makers. Product and model names are trademarks of their owners. Code MIT No Attribution, text CC BY 4.0, "
    "provided as is with no warranty, so review code that runs commands, edits files or fetches pages before you run it."
)

SKIP = {"mockups", "models", ".git", ".build", "_site", "__pycache__", "node_modules", "target", ".claude",
        ".gitignore", ".DS_Store", "Cargo.lock"}
LANGUAGES = {".py": "Python", ".ts": "TypeScript", ".rs": "Rust"}
# Files GitHub Pages serves with a wrong type (.ts as video/mp2t, .rs as XML, .py and files without an
# extension as binary; it ignores _headers). Each also goes out as <name>.txt, served as UTF-8 plain text.
PLAIN_TWINS = {".py", ".ts", ".rs", ".sh", ".toml", ""}
TEXT_SUFFIXES = {".py", ".ts", ".rs", ".md", ".json", ".sh", ".txt", ".toml", ""}
KEYWORDS = r"\b(if|then|else|while|do|for each|for|return|error|repeat|until|and|or|not)\b"

CSS = """
body { font-family: "Times New Roman", Times, serif; font-size: 18px; line-height: 1.45; color: #000; background: #fff; margin: 0; }
a { color: #0000EE; } a:visited { color: #551A8B; } a:active { color: #f00; }
.top { background: #000080; color: #fff; text-align: center; padding: 12px 16px 10px; }
.top a { color: #FFFF00; } .top a:visited { color: #FFCC66; }
.top .name { margin: 4px 0 2px; font-size: 18px; line-height: 1.2; font-weight: bold; }
.top .name a, .top .name a:visited { color: #FFCC00; text-decoration: none; } .top .name .b { font-size: 32px; }
.top .name .gap { display: inline-block; width: .55em; }
.top .by { font-size: 15px; margin: 2px 0 0; }
.stripe { height: 6px; background: linear-gradient(90deg, #f00 0 16.66%, #f90 0 33.33%, #ff0 0 50%, #0c0 0 66.66%, #00f 0 83.33%, #90f 0); }
.page.root { display: grid; grid-template-columns: minmax(0, 1fr) 210px; column-gap: 44px; max-width: 1280px; }
.root .main { grid-column: 1; min-width: 0; } .root .aside { grid-column: 2; padding-top: 78px; } .root .aside .xbox:last-child { margin-bottom: 4px; }
@media (min-width: 1200px) {
  .page.root { grid-template-columns: minmax(0, 1fr) 436px; column-gap: 30px; }
  .root .aside { display: flex; flex-direction: column; justify-content: center; gap: 40px; padding: 68px 0 2px; } .root .aside .xbox, .root .aside .xbox:last-child { margin: 0; padding: 12px 24px 8px 60px; } }
.root .list, .root .after, .root .foot { grid-column: 1 / -1; }
.hdr { background: #e4fbdc; border: 1px solid #7fb870; padding: 10px 20px 8px; margin: 4px 0 2px; }
.hdr .lead { font-size: 20px; margin: 0 0 8px; } .hdr .cols { display: grid; grid-template-columns: 1fr 1fr; column-gap: 34px; }
.hdr .cols h2 { margin: 4px 0 0; font-variant: small-caps; letter-spacing: .3px; font-size: 19px;
  text-decoration: underline; text-underline-offset: 3px; }
.hdr .cols > div + div { border-left: 1px solid #7fb870; padding-left: 30px; }
.hdr ul { margin: 4px 0 8px; padding-left: 22px; } .hdr li { margin: 4px 0; } .hdr code { white-space: nowrap; }
.after .secs { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); column-gap: 32px; } .after .secs .wide { grid-column: 1 / -1; }
.after .secs > section:nth-child(even):not(.wide) { border-left: 1px solid #999; padding-left: 32px; }
.after .secs .wide > p, .after .secs .wide > ul { max-width: 36em; }
address { font-size: 14px; margin-top: 14px; }
.models { font-size: 15px; margin: 12px 0 4px; }
.chip { display: inline-block; margin: 2px 2px; padding: 0 7px; white-space: nowrap; background: #ece9d8;
        border: 2px outset #f4f2ea; border-right-color: #8f8b7d; border-bottom-color: #8f8b7d; }
.chip a { padding: 4px 0; }
.xbox { display: block; position: relative; margin: 0 0 64px; padding: 16px 9px 10px; background: #fff; color: #000; text-align: center;
  text-decoration: none; font-size: 15px; line-height: 1.3; border: 2px solid; border-color: #fff #808080 #808080 #fff; box-shadow: 0 0 0 1px #000; }
.xbox:visited { color: #000; } .xbox .burst { position: absolute; top: -28px; left: -20px; transform: rotate(-14deg); }
.xbox b.t { display: block; font-size: 18px; text-decoration: underline; margin: 2px 0; } .xbox i { display: block; }
.xbox span { display: block; margin: 5px 0; } .xbox .go { font-weight: bold; font-size: 16px; text-decoration: underline; }
.xbox img { vertical-align: middle; } .xbox img.flip { transform: scaleX(-1); }
.page { max-width: 1000px; margin: 0 auto; padding: 0 20px 50px; }
.back { display: inline-block; margin: 14px 0 0; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 14px; text-decoration: none; }
.back:hover { text-decoration: underline; }
.index { display: block; font-size: 23px; margin: 14px 0 6px; font-family: ui-monospace, Menlo, Consolas, monospace; font-weight: bold;
  word-break: break-all; }
.index a { text-decoration: none; } .index a:hover { text-decoration: underline; }
.lswrap { overflow-x: auto; }
table.ls { border-collapse: collapse; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 14px; width: 100%; }
table.ls th { white-space: nowrap; text-align: left; border-bottom: 1px solid #000; padding: 3px 14px 3px 0; }
table.ls td { padding: 3px 14px 3px 0; vertical-align: top; white-space: nowrap; }
table.ls td.d { white-space: normal; font-family: "Times New Roman", Times, serif; font-size: 16.5px; line-height: 1.35; width: 99%; }
table.ls td.d, table.ls th.d { padding-right: 26px; } table.ls td:last-child, table.ls th:last-child { padding-right: 0; }
table.ls td.s, table.ls th.s { text-align: right; } table.ls td.t { font-size: 13px; }
table.ls.plain .t, table.ls.nosize .s { display: none; }
@media (max-width: 600px) {
  table.ls, table.ls tbody, table.ls tr, table.ls td { display: block; width: auto; }
  table.ls tr.h, table.ls td.m, table.ls td.s, table.ls td.i, table.ls td.t:empty { display: none; }
  table.ls td.t::before { content: "Tested: "; color: #444; }
  table.ls tr { padding: 7px 0; border-bottom: 1px dotted #999; } table.ls td { padding: 0; white-space: normal; } }
table.tree td { padding-top: 3px; padding-bottom: 3px; } table.tree .s { display: none; } table.ls td.t { white-space: nowrap; } table.tree tr.g td { padding-top: 9px; }
table.tree tr.grp td.n a, table.tree tr.grp td.n a:visited { color: #c0c; }
@media (min-width: 601px) { table.tree tr.f + tr.g td { border-top: 1px solid #ddd; padding-top: 12px; } }
table.tree .cnt { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13px; color: #555;
                  white-space: nowrap; }
table.tree tr.f td.d { font-size: 16.5px; } table.tree .tw { color: #888; }
table.tree tr.soon td.d { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13px; color: #555; }
@media (max-width: 900px) { table.tree td.m, table.tree th.m { display: none; } }
@media (max-width: 760px) {
  .page.root { display: flex; flex-direction: column; } .root .main { display: contents; }
  .root .aside { order: 1; display: flex; gap: 22px; padding: 30px 0 8px; } .root .aside .xbox { flex: 1; margin: 0; font-size: 14px; }
  .root .list, .root .after { order: 2; } .root .foot { order: 3; }
  .hdr { padding: 8px 14px 6px; } }
@media (max-width: 600px) {
  table.tree tr.f { padding: 3px 0 3px 18px; border-bottom: 0; } table.tree tr.f .tw { display: none; }
  table.tree tr.g { border-bottom: 0; border-top: 1px solid #000; margin-top: 10px; padding-top: 6px; }
  table.tree tr.h + tr.g { border-top: 0; margin-top: 0; } }
.in.soon { color: #555; }
.in { display: block; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13px; margin: 1px 0 3px; color: #444; }
.tagdraft { color: #a00; }
/* Results, one scale everywhere: green all passed, orange some failed, red none passed, grey not tried. */
.tagok, .tagpart, .tagfail, .tagnot, span.tagdraft { display: inline-block; padding: 0 5px; border: 1px solid;
  line-height: 1.35; margin: 1px 0; }
.tagok { background: #c9f0c2; border-color: #2e9a2e; color: #064d06; }
.tagpart { background: #ffe2bf; border-color: #e07800; color: #6b3a00; }
.tagfail, span.tagdraft { background: #ffd6d6; border-color: #d33; color: #800; }
.tagnot { background: #e6e6e6; border-color: #7a7a7a; color: #333; }
.tagok a, .tagpart a, .tagfail a, .tagok a:visited, .tagpart a:visited, .tagfail a:visited { color: inherit; }
hr { border: 0; border-top: 1px solid #000; margin: 10px 0; }
.page.wide { max-width: 1080px; }
.phead h1 { font-size: 32px; margin: 16px 0 0; line-height: 1.15; }
.phead .lead { font-size: 20px; line-height: 1.4; margin: 6px 0 10px; max-width: 34em; } .phead .lead code { font-size: .8em; }
.phead > p { max-width: 36em; margin: 6px 0; } .phead { margin-bottom: 12px; }
dl.facts { display: grid; grid-template-columns: 6.2em 1fr; column-gap: 10px; row-gap: 1px; margin: 0 0 6px; font-size: 15.5px; max-width: 46em; }
dl.facts dt { font-variant: small-caps; letter-spacing: .3px; color: #333; } dl.facts dd { margin: 0; }
dl.facts dd > a { white-space: nowrap; }  /* a linked function name never breaks at its hyphen */
table.ls td { padding-top: 2px; padding-bottom: 2px; } table.ls tr.soon td { color: #666; }
table.ls tr.soon td.d { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 13px; }
nav.toc { font-size: 16px; line-height: 1.6; margin: 14px 0 0; padding: 6px 0 7px; border-top: 1px solid #000; border-bottom: 1px solid #000; }
nav.toc b { font-variant: small-caps; letter-spacing: .3px; margin-right: 4px; } nav.toc a { white-space: nowrap; } .sep { color: #666; }
.readme > p, .readme > ul, .readme > ol, .readme > dl, .readme > h3, .readme .col { max-width: 36em; }
.readme h2 { font-size: 21px; margin: 34px 0 6px; font-variant: small-caps; letter-spacing: .4px; border-top: 2px solid #000; padding-top: 4px; }
.readme.num { counter-reset: s; }
.readme.num h2::before { counter-increment: s; content: counter(s); display: inline-block; min-width: 1.4em; font-variant: normal; font-weight: normal;
  font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 15px; color: #444; }
.sec { position: relative; } a.up { position: absolute; right: 0; top: 10px; font-size: 13px; background: #fff; padding-left: 8px; }
.readme h3 { font-size: 17px; margin: 22px 0 4px; font-style: italic; }
.readme p { margin: 8px 0; } .readme ul, .readme ol { margin: 6px 0; padding-left: 24px; } .readme li { margin: 5px 0; }
.fa { display: grid; grid-template-columns: fit-content(540px) minmax(0, 1fr); column-gap: 34px; align-items: start; }
.fa .col { position: sticky; top: 10px; min-width: 0; } .fa .col code { overflow-wrap: anywhere; }
.fa .col ol { font-size: 17px; } .fa .col li { margin: 0 0 9px; }
.ln { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; color: #555; white-space: nowrap; }
dl.qa dt { font-weight: bold; margin-top: 10px; } dl.qa dd { margin: 2px 0 0 24px; }
nav.pn { margin-top: 30px; border-top: 1px solid #000; border-bottom: 1px solid #000; padding: 6px 0; font-size: 16px; }
mark { background: #fff176; padding: 0 2px; }
code { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: .85em; color: #b3130b; }
pre { background: #f6f6f2; border: 1px solid #c9c9c0; padding: 9px 11px; overflow-x: auto; font-size: 13.5px; line-height: 1.42; margin: 8px 0; }
pre code { font-size: inherit; color: #111; }
pre .kw { color: blue; font-weight: bold; } pre .pp { color: darkblue; font-weight: bold; } pre .bi { color: darkblue; }
pre .ty { color: darkgreen; } pre .cl { color: #007373; } pre .fn { color: black; font-weight: bold; }
pre .st { color: #c00000; } pre .sc { color: darkmagenta; } pre .cm { color: brown; font-style: italic; }
pre .nu { color: purple; } pre .op { color: darkred; } pre .out { color: #555; }
pre.algo { background: #fff; border: 0; border-top: 2px solid #000; border-bottom: 2px solid #000; font-size: 14px; line-height: 1.55; padding: 8px 4px; }
pre.algo .name { font-weight: bold; } pre.algo b { color: #000; } pre.algo i { color: #444; }
.flowwrap { margin: 10px 0 4px; } svg.flow { max-width: 100%; height: auto; display: block; }
details.code { border: 1px solid #000; margin: 6px 0; }
details.code > summary { cursor: pointer; padding: 5px 10px; background: #e8e8e8; font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 14px;
  display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; }
details.code > summary::before { content: "\\25B8"; } details.code[open] > summary::before { content: "\\25BE"; }
details.code > summary .meta { font-family: "Times New Roman", Times, serif; font-size: 15.5px; color: #333; }
details.code > summary .acts { margin-left: auto; font-family: "Times New Roman", Times, serif; font-size: 15px; } .acts a { margin-left: 8px; }
details.code > pre { margin: 0; border: 0; border-top: 1px solid #000; max-height: 640px; overflow: auto; }
button.copy { font: inherit; font-size: 13px; cursor: pointer; }
table.res { border-collapse: collapse; font-size: 16px; margin: 10px 0 6px; border-top: 2px solid #000; border-bottom: 2px solid #000; }
table.res th, table.res td { text-align: left; padding: 3px 18px 3px 0; font-weight: normal; border: 0; }
table.res thead th { border-bottom: 1px solid #000; font-weight: bold; } table.res tbody th { white-space: nowrap; }
table.res td { white-space: nowrap; }
table.res tbody.grp tr:last-child > * { border-bottom: 1px solid #999; }
td.pass { color: #060; } td.part { color: #965800; } td.fail { color: #a00; }
table.res td.why { white-space: normal; font-size: 15px; min-width: 16em; }
table.res .cn { font-weight: normal; font-size: 13.5px; }
table.res th .small { font-size: 13px; }
p.cap, .fa figcaption { font-size: 14px; color: #333; margin: 4px 0; }
.readme table:not(.res) { border-collapse: collapse; } .readme table:not(.res) th, .readme table:not(.res) td { border: 1px solid #000; padding: 3px 9px; }
.small { font-size: 14px; color: #333; }
.fhead { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 16px; margin: 4px 0 6px; font-size: 16px; }
.fhead .what { flex: 1 1 30em; } .fhead .acts { white-space: nowrap; }
.langs { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 14px; margin: 0 0 4px; } .langs b { background: #fff176; padding: 0 3px; }
pre.file { counter-reset: ln; padding-left: 6px; }
pre.file .l::before { counter-increment: ln; content: counter(ln); display: inline-block; width: 2.6em; margin-right: 1.2em; text-align: right;
  color: #6b6b6b; -webkit-user-select: none; user-select: none; }
pre.file .l:target { background: #fff176; }
.fbot { font-size: 15px; }
.foot { margin-top: 40px; border-top: 1px solid #000; padding-top: 8px; font-size: 14px; color: #333; }
pre.wrap { white-space: pre-wrap; } [hidden] { display: none !important; }
:focus-visible { outline: 2px solid #000; outline-offset: 2px; } .top :focus-visible { outline-color: #ff0; }
.back:focus-visible, .index a:focus-visible { text-decoration: underline; }
.skip { position: absolute; left: -999px; }
.skip:focus { left: 8px; top: 8px; background: #fff; padding: 2px 6px; z-index: 1; }
.jump { display: none; font-size: 16px; margin: 4px 0 0; } @media (max-width: 760px) { .jump { display: block; } }
#find { font-size: 16px; margin: 10px 0 2px; } #find label { margin-right: 10px; white-space: nowrap; }
#find input, #find select, #find button { font: inherit; font-size: 15px; }
#find input[type=search] { max-width: 100%; }
#fs { margin: 4px 0 0; font-size: 15px; min-height: 1.2em; } .in.kn { color: #555; }
/* The colour profile. Each colour means one thing and each kind of thing keeps its colour on every page:
   light tints of the banner stripe with black text, like the flowchart shapes. */
#find { background: #eef3ff; border: 1px solid #9fb4e6; padding: 8px 12px; } #find #fs:empty { display: none; }
#find label, #find .fmw { display: inline-flex; align-items: baseline; gap: 5px; max-width: 100%; }  /* fields shrink */
#find input[type=search] { min-width: 0; flex: 0 1 auto; } #find .fmw { margin-right: 10px; }
/* The Model menu is the site's own: a raised button like the model chips, a plain list, the highlighted row navy
   like the banner and the chosen model in bold. Reset is raised the same way. */
#find .pick { position: relative; min-width: 0; }
#fpb, #fr { font: inherit; font-size: 15px; color: #000; background: #ece9d8; cursor: pointer; padding: 1px 10px;
  border: 2px outset #f4f2ea; border-right-color: #8f8b7d; border-bottom-color: #8f8b7d; }
#fpb:active, #fr:active { border-style: inset; }
#fpb { display: inline-flex; align-items: baseline; gap: 10px; max-width: 100%; min-width: 11em; text-align: left; }
#fpv { flex: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
#fpb::after { content: "\\25BE"; }
#fpl { position: absolute; left: 0; top: 100%; z-index: 5; margin: 3px 0 0; padding: 2px 0; list-style: none;
  background: #fff; border: 1px solid #000; box-shadow: 3px 3px 0 rgba(0, 0, 0, .25); width: max-content;
  max-width: calc(100vw - 16px); max-height: 60vh; overflow-y: auto; font-size: 15px; }
#fpl li { padding: 3px 14px 3px 8px; cursor: pointer; white-space: nowrap; }
#fpl li[aria-selected="true"] { font-weight: bold; } #fpl li.act { background: #000080; color: #fff; }
#fpl .n { color: #555; font-size: 13.5px; font-weight: normal; } #fpl li.act .n { color: #d8d8ff; }
.pick .sw { display: inline-block; width: .75em; height: .75em; margin-right: 7px; vertical-align: -1px;
  border: 1px solid #000; background: var(--ms); }
#fpl li:first-child .sw { border-color: transparent; }  /* "Any" lines up with the models */
/* Groups, in the order of the banner stripe: a band and bars in the listing, the chip and rules on their pages. */
.g0 { --g: #e6e6e6; --gs: #7a7a7a; } .g1 { --g: #ffd6d6; --gs: #d33; } .g2 { --g: #ffe2bf; --gs: #e07800; }
.g3 { --g: #fff0a6; --gs: #c9a400; } .g4 { --g: #c9f0c2; --gs: #2e9a2e; } .g5 { --g: #d4e2ff; --gs: #2f5fd0; }
.g6 { --g: #ead9ff; --gs: #7a3fd0; } .g7 { --g: #cdeff0; --gs: #1a9a9a; } .g8 { --g: #ffd6ee; --gs: #d0408a; }
table.tree tr.g[class*=" g"] td { background: var(--g); }
table.tree tr.g[class*=" g"] td:first-child,
table.tree tr.f[class*=" g"] td:first-child { box-shadow: inset 6px 0 0 var(--gs); }
table.tree tr.g[class*=" g"] td:first-child { padding-left: 12px; }
table.tree tr.grp[class*=" g"] td.n a, table.tree tr.grp[class*=" g"] td.n a:visited { color: #000; font-weight: bold; }
.index a.gchip { background: var(--g); border: 1px solid var(--gs); padding: 0 6px; margin: 0 2px; }
main:is(.g0, .g1, .g2, .g3, .g4, .g5, .g6, .g7, .g8) .phead h1 { border-left: 8px solid var(--gs); padding-left: 10px; }
main:is(.g0, .g1, .g2, .g3, .g4, .g5, .g6, .g7, .g8) .readme h2 { border-top: 3px solid var(--gs); }
@media (max-width: 600px) {
  table.tree tr.g[class*=" g"] { border-left: 6px solid var(--gs); background: var(--g); padding-left: 8px; }
  table.tree tr.f[class*=" g"] { border-left: 6px solid var(--gs); }
  table.tree tr.g[class*=" g"] td { background: none; box-shadow: none; } }
/* Results tables use the same scale as the Tested column. */
table.res td.pass, table.res td.part, table.res td.fail { padding: 3px 10px; border: 2px solid #fff; }
table.res td.pass { background: #c9f0c2; color: #064d06; } table.res td.part { background: #ffe2bf; color: #6b3a00; }
table.res td.fail { background: #ffd6d6; color: #800; }
/* Model families: the chip, and a square beside the model in every results table. */
.m-qwen { --m: #e3d3ff; --ms: #7a3fd0; } .m-llama { --m: #cfe0ff; --ms: #2f5fd0; }
.m-gemma { --m: #c6ecec; --ms: #1a9a9a; } .m-deepseek { --m: #ffd6ee; --ms: #d0408a; }
.chip[class*="m-"] { background: var(--m); }
table.res tbody th[class*="m-"]::before { content: ""; display: inline-block; width: .75em; height: .75em;
  margin-right: 6px; background: var(--ms); border: 1px solid #000; vertical-align: -1px; }
/* Languages: Python yellow, TypeScript blue, Rust orange, on code bars, file lists and the switcher. */
.lang-py { --l: #fff0a6; --ls: #c9a400; } .lang-ts { --l: #d4e2ff; --ls: #2f5fd0; }
.lang-rs { --l: #ffe2bf; --ls: #e07800; }
details.code[class*="lang-"] > summary { background: var(--l); }
.langs [class*="lang-"], table.ls td.i [class*="lang-"] { background: var(--l); border: 1px solid var(--ls);
  padding: 0 4px; }
/* Front-page sections by kind: about, testing, limits, AI assistants, security, licence. */
.k-info { --k: #d4e2ff; --ks: #2f5fd0; } .k-ok { --k: #c9f0c2; --ks: #2e9a2e; } .k-warn { --k: #ffe2bf; --ks: #e07800; }
.k-ai { --k: #ead9ff; --ks: #7a3fd0; } .k-bad { --k: #ffd6d6; --ks: #d33; } .k-plain { --k: #e6e6e6; --ks: #7a7a7a; }
section[class*="k-"] > h2 { background: var(--k); box-shadow: inset 6px 0 0 var(--ks); padding: 3px 10px 3px 14px;
  border-top: 0; }
@media (max-width: 1100px) {
  .after .secs { grid-template-columns: minmax(0, 1fr); }
  .after .secs > section:nth-child(even):not(.wide) { border-left: 0; padding-left: 0; } }
@media (max-width: 1000px) {
  .fa { grid-template-columns: minmax(0, 1fr); } .fa .col { position: static; margin-top: 12px; }
  .hdr .cols { grid-template-columns: minmax(0, 1fr); }
  .hdr .cols > div + div { border-left: 0; padding-left: 0; border-top: 1px solid #7fb870; } }
@media (max-width: 900px) {
  table.res, table.res thead, table.res tbody { display: block; }
  table.res tr { display: flex; flex-wrap: wrap; column-gap: 16px; }  /* counts wrap when a phone is too narrow */
  table.res thead th:first-child, table.res th.whyh, table.res td:empty { display: none; }
  table.res thead th, table.res tbody th, table.res td[colspan], table.res td.why { flex: 0 0 100%;
    box-sizing: border-box; }
  table.res td[colspan] { white-space: normal; }  /* "Python 29 of 29, TypeScript ..." wraps on a narrow phone */
  table.res td[data-c]::before { content: attr(data-c) " "; color: #444; }
  table.res td.why { min-width: 0; font-size: 14px; color: #333; padding: 0 0 6px; }
  table.res tbody th { white-space: normal; } }
@media (max-width: 600px) {
  .page { padding: 0 14px 40px; } .index { font-size: 19px; }
  .phead h1 { font-size: 28px; } .phead .lead { font-size: 18.5px; }
  dl.facts { grid-template-columns: 5.4em 1fr; font-size: 15px; } dl.facts dd { margin-bottom: 3px; }
  table.ls.plain tr:not(.h) { display: grid; grid-template-columns: 9.5em 3.2em 1fr; column-gap: 8px; padding: 2px 0; border-bottom: 1px dotted #bbb; }
  table.ls.plain:not(.nosize) td.s { display: block; grid-column: 2; grid-row: 1; text-align: left; }
  table.ls.plain td.d { grid-column: -2 / -1; grid-row: 1; font-size: 15px; width: auto; padding-right: 0; } table.ls.plain.nosize tr { grid-template-columns: 9.5em 1fr; }
  table.ls td.d { width: auto; padding-right: 0; } p code, li code, dd code, td code { overflow-wrap: anywhere; }
  table.ls:not(.plain):not(.tree) tr:not(.h) { display: grid; grid-template-columns: 1fr auto; column-gap: 8px; }
  table.ls:not(.plain):not(.tree) td.t { grid-column: 2; grid-row: 1; } table.ls:not(.plain):not(.tree) td.t::before { content: none; }
  table.ls:not(.plain):not(.tree) td.d { grid-column: 1 / -1; grid-row: 2; }
  nav.toc { font-size: 15.5px; } .readme h2 { font-size: 19px; } a.up { display: none; }
  .flowwrap, .readme pre, details.code, pre.file { margin-left: -14px; margin-right: -14px; }
  details.code, pre.file { border-left: 0; border-right: 0; } pre.file { font-size: 12.5px; } pre.file .l::before { width: 2em; margin-right: .8em; }
  pre.algo { font-size: 12.5px; padding: 8px 14px; } pre.algo i::before { content: "\\A    "; }
  table.res { font-size: 14.5px; width: 100%; } table.res th, table.res td { padding-right: 8px; }
  nav.pn { font-size: 15px; line-height: 1.7; }
  table.res tr { column-gap: 8px; } table.res td.pass, table.res td.part, table.res td.fail { padding: 3px 7px; } }
@media print {
  body { font-size: 11.5pt; }
  .top { background: none; color: #000; padding: 0 0 4px; border-bottom: 1.5pt solid #000; }
  .top a, .top a:visited, .top .name a, .top .name a:visited { color: #000; }
  .stripe, .back, a.up, .acts, button.copy, .fbot, .root .aside, nav.pn, .jump, #find { display: none; }
  pre, details.code > pre { white-space: pre-wrap; overflow-wrap: anywhere; max-height: none; overflow: visible; }
  h2, h3, .sec, summary { break-after: avoid; } svg.flow, table.res tr { break-inside: avoid; }
  a { color: #000; } }
"""

# Two boxes beside the introduction on the first page: the author's other free sites.
BURST = ('<svg class="burst" viewBox="0 0 100 100" width="66" height="66" aria-hidden="true"><polygon points="100.0,50.0 84.8,59.3 '
         '93.3,75.0 75.5,75.5 75.0,93.3 59.3,84.8 50.0,100.0 40.7,84.8 25.0,93.3 24.5,75.5 6.7,75.0 15.2,59.3 0.0,50.0 15.2,40.7 '
         '6.7,25.0 24.5,24.5 25.0,6.7 40.7,15.2 50.0,0.0 59.3,15.2 75.0,6.7 75.5,24.5 93.3,25.0 84.8,40.7" fill="#fff" stroke="#000" '
         'stroke-width="3"/><text x="50" y="58" text-anchor="middle" font-family="Times New Roman,Times,serif" font-weight="bold" '
         'font-size="22" fill="#000">FREE!</text></svg>')
GO = ('<span><img src="tools/assets/arrow.gif" width="24" height="16" alt=""> <b class="go">Click here!</b> '
      '<img src="tools/assets/arrow.gif" width="24" height="16" alt="" class="flip"></span>')
SIDE_BOXES = (
    '<a class="xbox" href="https://machine-unlearning.shreyanbasuray.com/">' + BURST +
    '<b>New course</b><b class="t">Machine Unlearning, explained simply</b>'
    '<i>An open-access course by Shreyan Basu Ray.</i>'
    '<span>Learn how to make a trained AI model forget someone&rsquo;s data, and how to check that it really did.</span>'
    '<span>Explainers, quizzes and runnable notebooks.</span>' + GO + '</a>'
    '<a class="xbox" href="https://ml-questions.shreyanbasuray.com/">' + BURST +
    '<b>Question bank</b><b class="t">Core Machine Learning Questions</b>'
    '<i>By Shreyan Basu Ray.</i>'
    '<span>Core ML exam and interview questions, each with the best way to answer it and the best free reading.</span>'
    '<span>Over 1,700 questions in 16 topics.</span>' + GO + '</a>'
)

FINDER_JS = """
(function () {
  var data = JSON.parse(document.getElementById('fdata').textContent);
  var table = document.querySelector('table.tree'); if (!table) return;
  var form = document.createElement('div'); form.id = 'find';
  var tried = {};
  data.models.forEach(function (m) {
    tried[m] = 0;
    for (var id in data.rows) if (data.rows[id].r[m] === 'pass' || data.rows[id].r[m] === 'fail') tried[m]++; });
  var opts = data.models.map(function (m) { return '<option value="' + m + '">' + data.names[m] + '</option>'; });
  // The Model menu is the site's own list, not the device's: a button and a listbox. The hidden select keeps the value.
  var items = data.models.map(function (m, i) {
    return '<li role="option" id="fpo' + (i + 1) + '" data-v="' + m + '"><span class="sw ' + data.fam[m] + '"></span>' +
      data.names[m] + ' <span class="n">tried on ' + tried[m] + '</span></li>'; });
  form.innerHTML = '<label>Search <input type="search" id="fq" size="30" ' +
    'placeholder="compact, undo, /rewind, permission"></label> ' +
    '<span class="fmw"><span id="fml">Model</span> <span class="pick" id="fp">' +
    '<button type="button" id="fpb" aria-haspopup="listbox" aria-expanded="false" aria-labelledby="fml fpv">' +
    '<span id="fpv">Any</span></button><ul id="fpl" role="listbox" aria-labelledby="fml" tabindex="-1" hidden>' +
    '<li role="option" id="fpo0" data-v=""><span class="sw"></span>Any</li>' + items.join('') + '</ul></span></span> ' +
    '<select id="fm" hidden><option value="">Any</option>' + opts.join('') + '</select>' +
    '<label id="fhl" hidden><input type="checkbox" id="fh"> Hide failed and not tried</label> ' +
    '<button type="button" id="fr">Reset</button><p id="fs" role="status"></p>';
  table.closest('.lswrap').before(form);
  var q = document.getElementById('fq'), m = document.getElementById('fm'), h = document.getElementById('fh');
  var words = {pass: ['passed', 'tagok'], fail: ['failed', 'tagfail'], 'try': ['not tried', 'tagnot'],
               none: ['no model needed', 'tagnot']};
  var rows = [].slice.call(table.querySelectorAll('tr'));
  rows.forEach(function (tr) { var t = tr.querySelector('td.t'); if (t) tr.dataset.t = t.innerHTML; });
  var pick = document.getElementById('fp'), pb = document.getElementById('fpb'), pl = document.getElementById('fpl');
  var choices = [].slice.call(pl.querySelectorAll('li')), act = 0;
  function sync() {  // the button and the list show the model the filter uses
    choices.forEach(function (o) { o.setAttribute('aria-selected', o.dataset.v === m.value ? 'true' : 'false'); });
    document.getElementById('fpv').innerHTML = m.value ?
      '<span class="sw ' + data.fam[m.value] + '"></span>' + data.names[m.value] : 'Any'; }
  function mark(i, pointer) {  // the highlighted row, moved by the keys or the pointer
    act = Math.max(0, Math.min(choices.length - 1, i));
    choices.forEach(function (o, j) { o.classList.toggle('act', j === act); });
    pl.setAttribute('aria-activedescendant', choices[act].id);
    if (!pointer) choices[act].scrollIntoView({block: 'nearest'}); }
  function open() {
    pl.hidden = false; pb.setAttribute('aria-expanded', 'true'); pl.style.left = '';
    var r = pl.getBoundingClientRect();  // keep the list on screen on a narrow phone
    if (r.right > window.innerWidth - 8) pl.style.left = Math.round(window.innerWidth - 8 - r.right) + 'px';
    mark(choices.map(function (o) { return o.dataset.v; }).indexOf(m.value)); pl.focus(); }
  function close(back) {
    if (pl.hidden) return; pl.hidden = true; pb.setAttribute('aria-expanded', 'false'); if (back) pb.focus(); }
  function choose(i) { m.value = choices[i].dataset.v; update(); close(true); }
  pb.addEventListener('click', function () { if (pl.hidden) open(); else close(true); });
  pb.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); open(); } });
  pl.addEventListener('keydown', function (e) {
    var k = e.key, n = choices.length;
    if (k === 'ArrowDown') mark(act + 1); else if (k === 'ArrowUp') mark(act - 1);
    else if (k === 'Home') mark(0); else if (k === 'End') mark(n - 1);
    else if (k === 'Enter' || k === ' ') choose(act);
    else if (k === 'Escape') close(true);
    else if (k === 'Tab') { close(false); return; }
    else if (k.length === 1) {  // a letter jumps to the next row that starts with it
      for (var j = 1; j <= n; j++) {
        var at = (act + j) % n;
        if (choices[at].textContent.trim().toLowerCase()[0] === k.toLowerCase()) { mark(at); break; } }
    } else return;
    e.preventDefault(); });
  pl.addEventListener('mousedown', function (e) { e.preventDefault(); });  // a click keeps the focus in the list
  pl.addEventListener('click', function (e) { var o = e.target.closest('li'); if (o) choose(choices.indexOf(o)); });
  pl.addEventListener('mousemove', function (e) {
    var o = e.target.closest('li'); if (o) mark(choices.indexOf(o), true); });
  pl.addEventListener('blur', function () {
    setTimeout(function () { if (!pick.contains(document.activeElement)) close(false); }, 0); });
  document.addEventListener('mousedown', function (e) { if (!pick.contains(e.target)) close(false); });
  function update(push) {
    sync();
    var text = q.value.trim().toLowerCase(), terms = text ? text.split(/\\s+/) : [];
    var model = m.value, shown = 0, all = 0;
    var count = {pass: 0, fail: 0, 'try': 0, none: 0};
    document.getElementById('fhl').hidden = !model;
    rows.forEach(function (tr) {
      var id = tr.dataset.id, row = id && data.rows[id], t = tr.querySelector('td.t'), d = tr.querySelector('td.d');
      if (!row) {
        if (tr.classList.contains('g') && !tr.classList.contains('grp')) tr.hidden = !!(terms.length || model);
        return;
      }
      all++;
      var inWords = terms.every(function (w) { return row.words.indexOf(w) >= 0; });
      var inKnown = !inWords && terms.length &&
        terms.every(function (w) { return (row.words + ' ' + row.known_lc).indexOf(w) >= 0; });
      var r = model ? row.r[model] : '';
      var ok = (inWords || inKnown) && !(model && h.checked && (r === 'fail' || r === 'try'));
      tr.hidden = !ok; if (ok) { shown++; if (model) count[r]++; }
      var k = d.querySelector('.kn'); if (k) k.remove();
      if (ok && inKnown) {
        var known = row.known.replace(/[<&]/g, '');
        d.insertAdjacentHTML('beforeend', '<span class="in kn">known as: ' + known + '</span>');
      }
      t.innerHTML = model ? '<span class="' + words[r][1] + '">' + words[r][0] + '</span>' : tr.dataset.t;
    });
    rows.forEach(function (tr) {  // a group heading shows while any of its rows does
      if (!tr.classList.contains('grp')) return;
      var g = tr.dataset.id, any = rows.some(function (x) {
        return x.dataset.id && x.dataset.id.indexOf(g + '/') === 0 && !x.hidden; });
      tr.hidden = !!(terms.length || model) && !any; });
    table.querySelectorAll('tr.soon').forEach(function (tr) { tr.hidden = !!(terms.length || model); });
    var s = '';
    if (model) s = 'On ' + data.names[model] + ', ' + count.pass + ' passed every real-model case, ' +
      count.fail + ' failed at least one, ' +
      count['try'] + ' were not tried and ' + count.none + ' call no model.';
    if (terms.length) {
      s += (s ? ' ' : '') + 'Showing ' + shown + ' of ' + all + ' pages for \\u201c' + q.value.trim() + '\\u201d.';
    }
    document.getElementById('fs').textContent = s;
    if (push !== false) {
      var u = new URLSearchParams(); if (text) u.set('q', q.value.trim()); if (model) u.set('model', model);
      history.replaceState(null, '', location.pathname + (u.toString() ? '?' + u : '') + location.hash); }
  }
  var u = new URLSearchParams(location.search);
  if (u.get('q')) q.value = u.get('q'); if (u.get('model') && data.names[u.get('model')]) m.value = u.get('model');
  q.addEventListener('input', update); m.addEventListener('change', update); h.addEventListener('change', update);
  document.getElementById('fr').addEventListener('click', function () {
    q.value = ''; m.value = ''; h.checked = false; update(); });
  if (q.value || m.value) update(false); else sync();
})();
"""

COPY_JS = """
document.addEventListener('click', function (e) {
  if (!e.target.matches('button.copy')) return;
  e.preventDefault();  // a button inside a closed code box must not open it
  var pre = e.target.closest('details, .fileview').querySelector('pre');
  navigator.clipboard.writeText(pre.textContent).then(function () {
    e.target.textContent = 'Copied'; setTimeout(function () { e.target.textContent = 'Copy'; }, 1200);
  });
});
"""


def visible(path):
    return path.name not in SKIP and not path.name.startswith(".")


def visible_path(path):
    # True if no part of the path is skipped (a file inside .build or _site is not part of the site).
    return all(part not in SKIP and not part.startswith(".") for part in path.relative_to(ROOT).parts)


def content_date(path):
    # When the content last changed: for a directory, the newest of its files. Test results do not count.
    if path.is_file():
        return modified(path)
    dates = [modified(f) for f in path.rglob("*")
             if f.is_file() and visible_path(f) and f.name != "VERIFIED" and f.parent.name != "runs"]
    return max(dates) if dates else modified(path)


def first_sentence(readme):
    # The one-line description: the first paragraph after the title.
    if not readme.exists():
        return ""
    para = []
    for line in readme.read_text().splitlines()[1:]:
        if line.strip():
            para.append(line.strip())
        elif para:
            break
    return " ".join(para)


def inline(text):
    # A one-line description as HTML: escaped, with `code` marked up.
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text))


def row_text(d):
    # A directory's description for a listing row. The row already shows the name, so "`name` does x." becomes "Does x."
    text = first_sentence(d / "README.md")
    rest = text[len(d.name) + 3:] if text.startswith("`%s` " % d.name) else ""
    return inline(rest[0].upper() + rest[1:] if rest else text)


def is_function_dir(d):
    return (d / "test" / "scenarios.json").exists()


def functions_under(d):
    return sorted(p for p in d.rglob("*") if p.is_dir() and visible_path(p) and is_function_dir(p))


def verified_status(d):
    # ('ok' | 'draft', text) for a function directory.
    v = d / "VERIFIED"
    if not v.exists():
        return "draft", "draft, not yet verified"
    text = v.read_text()
    line = next((l for l in text.splitlines() if l.startswith("scripted: ")), "")
    results = re.findall(r"(python|typescript|rust) (\d+)/(\d+)", line)
    if len(results) == 3 and all(a == b and int(b) > 0 for _, a, b in results):
        live = len(live_blocks(d))
        return "ok", "verified" + (", %d real model%s" % (live, "" if live == 1 else "s") if live else "")
    return "draft", "draft, tests not passing in all three languages"


def tested(d, href=""):
    # The "Tested" cell of a listing row: scripted result, then how many real models passed every case,
    # linked to the page's results so phones and keyboards reach what the tooltip says.
    if not d.is_dir() or not is_function_dir(d):
        return ""
    kind, _ = verified_status(d)
    if kind != "ok":
        return '<span class="tagdraft" title="The scripted cases do not yet pass in all three languages.">draft</span>'
    clean, tried = real_models(d)
    title = "Every scripted case passes in Python, TypeScript and Rust."
    models = ""
    if tried:
        title += " Real models: %s." % models_text(d)
        count = "%d/%d models" % (clean, tried)
        count = '<a href="%s#how-it-was-tested">%s</a>' % (href, count) if href else count
        tag = "tagok" if clean == tried else "tagfail" if clean == 0 else "tagpart"
        models = '<br><span class="%s">%s</span>' % (tag, count)
    return '<span title="%s"><span class="tagok">pass</span>%s</span>' % (html.escape(title), models)


def describe(path):
    if path.is_dir() and path.name == "runs" and path.parent.name == "test":
        return "real-model run logs, one file per model"
    if path.is_dir():
        text = row_text(path)
        if is_function_dir(path):
            pass
        else:
            inside = [p for p in sorted(path.iterdir()) if p.is_dir() and visible(p) and p.name != "test"]
            if inside:
                links = ['<a href="%s/%s/">%s</a>' % (path.name, p.name, p.name) for p in inside]
                text += '<span class="in">inside: %s</span>' % " &middot; ".join(links)
            names = planned_names(path)
            if names:
                text += '<span class="in soon">planned: %s</span>' % " &middot; ".join(html.escape(n) for n in names)
        return text
    name, suffix = path.name, path.suffix
    known = {"README.md": "the page shown below", "llms.txt": "the full detail, for AI assistants",
             "VERIFIED": "test results, written by the test runner",
             "scenarios.json": "test cases shared by all three languages",
             "LICENSE": "the code licence, MIT No Attribution", "LICENSE-DOCS": "the text licence, CC BY 4.0",
             "NOTICE": "licences of the tested models, trademarks, not affiliated",
             "SECURITY.md": "how to report a security problem privately",
             "models.tsv": "where each tested model comes from, with its SHA-256"}
    if name in known:
        return known[name]
    if path.parent.name == "runs" and suffix == ".json":
        return "every request and reply of the real-model runs, written by the test runner"
    if name.startswith("driver."):
        return "test adapter, " + LANGUAGES.get(suffix, "")
    return LANGUAGES.get(suffix, "")


def size_text(path):
    if path.is_dir():
        return "-"
    n = path.stat().st_size
    return "%d" % n if n < 1024 else "%.1fK" % (n / 1024)


@functools.lru_cache(maxsize=None)
def modified(path):
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", str(path)], cwd=ROOT,
                             capture_output=True, text=True).stdout.strip()
        if out:
            return out
    except OSError:
        pass
    return datetime.date.fromtimestamp(path.stat().st_mtime).isoformat()


def crumbs(rel_parts, depth, file_name=None):
    # 'Index of /a/b/' with each part linked.
    up = "../" * depth
    out = ['<a href="%s">/</a>' % (up or "./")]
    for i, part in enumerate(rel_parts):
        chip = ' class="gchip %s"' % group_class(part) if i == 0 and group_class(part) else ""
        out.append('<a%s href="%s">%s/</a>' % (chip, up + "/".join(rel_parts[: i + 1]) + "/", html.escape(part)))
    if file_name:
        out.append(html.escape(file_name))
    return "".join(out)


def breadcrumb(parts, file_name=None):
    # The "Index of /a/b/" trail as structured data, built from the same parts as the visible one.
    names = [SITE_TITLE] + list(parts) + ([file_name] if file_name else [])
    items = []
    for i, name in enumerate(names):
        item = {"@type": "ListItem", "position": i + 1, "name": name}
        if i < len(names) - 1:
            item["item"] = BASE_URL + "/" + "".join(part + "/" for part in parts[:i])
        items.append(item)
    return {"@type": "BreadcrumbList", "itemListElement": items}


def head_tags(url, title, about, date, graph=(), noindex=False, alternates=(), kind="article"):
    # Everything a crawler reads and a person does not see: canonical address, sharing tags, structured data.
    short = title[:-len(" - " + SITE_TITLE)] if title.endswith(" - " + SITE_TITLE) else title
    tags = ['<link rel="canonical" href="%s">' % html.escape(url)]
    if noindex:
        tags.append('<meta name="robots" content="noindex, follow">')
    else:
        INDEXED.append((url, date))
    for prop, value in (("og:type", kind), ("og:site_name", SITE_TITLE), ("og:title", short), ("og:description", about),
                        ("og:url", url), ("og:locale", "en_GB"), ("og:image", BASE_URL + "/tools/assets/card.png"),
                        ("og:image:width", "1200"), ("og:image:height", "630"),
                        ("og:image:alt", "The LLM Functions front page in an old Netscape window, with the model chips "
                                         "and the coloured list of functions")):
        tags.append('<meta property="%s" content="%s">' % (prop, html.escape(value)))
    if kind == "article":
        tags.append('<meta property="article:modified_time" content="%s">' % date)
    tags.append('<meta name="twitter:card" content="summary_large_image">')  # the 1200 x 630 card, uncropped
    tags.append('<meta name="twitter:creator" content="@shreyanbr">')
    for mime, href, label in alternates:
        tags.append('<link rel="alternate" type="%s" href="%s" title="%s">' % (mime, html.escape(href), label))
    if graph:
        data = json.dumps({"@context": "https://schema.org", "@graph": list(graph)}, ensure_ascii=False)
        tags.append('<script type="application/ld+json">%s</script>' % data.replace("</", "<\\/"))
    return "\n".join(tags)


def known_as(text, generic_only=False):
    # The names on the README's "Known as:" line, without the "(where it is used)" notes.
    # generic_only keeps the general names, which come after the last "(product)" note.
    line = re.search(r"^Known as: (.+)$", text, re.M)
    body = line.group(1).rstrip(".") if line else ""
    if generic_only and ")" in body:
        body = body.rpartition(")")[2]
    names = []
    for item in re.split(r",(?![^(]*\))", body) if body else []:  # commas outside ( )
        item = re.sub(r"\([^)]*\)", "", item)
        ticked = re.findall(r"`([^`]+)`", item)
        names += ticked or [item.strip(" .")]
    return [n for n in names if n and len(n) <= 40]


def function_graph(d, parts, url, about, date):
    # A function page: one technical article, its three code files, and where its claims come from.
    text = (d / "README.md").read_text()
    article = {"@type": "TechArticle", "@id": url + "#article", "mainEntityOfPage": url, "url": url, "headline": d.name,
               "description": about, "inLanguage": "en-GB", "author": {"@id": PERSON_ID}, "dateModified": date,
               "isPartOf": {"@id": BASE_URL + "/#website"}, "isAccessibleForFree": True}
    names = known_as(text, generic_only=True)  # product names stay out: the page is not that product's feature
    if names:
        article["alternateName"] = names
    sources = re.findall(r"\]\((https?://[^)\s]+)\)", text.partition("## In real tools")[2].partition("\n## ")[0])
    if sources:
        article["citation"] = sources
    code = [f for f in sorted(d.iterdir()) if f.suffix in LANGUAGES]
    if code:
        article["hasPart"] = [{"@type": "SoftwareSourceCode", "@id": url + f.name + ".html#code", "name": f.name,
                               "programmingLanguage": LANGUAGES[f.suffix], "url": url + f.name + ".html"} for f in code]
    return [article, PERSON, breadcrumb(parts)]


def page(title, body, depth, back=None, about="", cls="", head=""):
    up = "../" * depth
    arrow = '<a class="back" href="%s" title="Back">&larr; back</a>' % back if back else ""
    return """<!DOCTYPE html>
<html lang="en-GB"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="%s">
<title>%s</title>
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="icon" type="image/png" sizes="192x192" href="/tools/assets/icon-192.png">
<link rel="apple-touch-icon" href="/tools/assets/apple-touch-icon.png">
%s
<style>%s</style>
</head><body>
<a class="skip" href="#content">Skip to content</a>
<header class="top">
<%s class="name"><a href="%s">%s</a></%s>
<p class="by">%s</p>
</header><div class="stripe"></div>
<main class="page%s" id="content">
%s
%s
<footer class="foot">%s Site built %s.</footer>
</main>
<script>%s</script>
</body></html>
""" % (html.escape(about or TAGLINE), html.escape(title), head, CSS, "h1" if cls == "root" else "p", up or "./", TITLE_HTML,
       "h1" if cls == "root" else "p", AUTHOR_HTML, " " + cls if cls else "", arrow, body,
       DISCLAIMER, datetime.date.today().isoformat(), COPY_JS)


# Syntax colours, after GNU Source-highlight's default style: token type -> class, most specific first.
SYNTAX = ((Token.Comment.Preproc, "pp"), (Token.Comment, "cm"), (Token.Generic.Heading, "pp"),
          (Token.Generic.Subheading, "pp"),
          (Token.Name.Tag, "bi"), (Token.Keyword.Namespace, "pp"), (Token.Keyword.Type, "ty"),
          (Token.Keyword, "kw"), (Token.Name.Decorator, "pp"), (Token.Name.Attribute, "pp"), (Token.Name.Class, "cl"),
          (Token.Name.Function, "fn"), (Token.Name.Builtin, "bi"), (Token.Literal.String.Escape, "sc"),
          (Token.Literal.String, "st"), (Token.Literal.Number, "nu"), (Token.Operator, "op"))
LEXERS = {".py": "python", ".ts": "typescript", ".rs": "rust", ".json": "json", ".sh": "bash", ".toml": "toml",
          "python": "python", "py": "python", "typescript": "typescript", "ts": "typescript", "rust": "rust",
          "json": "json", "sh": "bash", "bash": "bash", "shell": "bash", "toml": "toml", "markdown": "markdown",
          "md": "markdown"}


def colour_lines(text, language):
    # The text as escaped HTML, one string per line, with each token in its colour class. A token that spans
    # lines (a long string or comment) is closed at each line end, so every line stands on its own.
    if language not in LEXERS:
        return [html.escape(line) for line in text.split("\n")]
    lines = [[]]
    for kind, value in lex(text, get_lexer_by_name(LEXERS[language], stripnl=False, ensurenl=False)):
        cls = next((c for t, c in SYNTAX if kind in t), "")
        for n, piece in enumerate(value.split("\n")):
            if n:
                lines.append([])
            if piece:
                lines[-1].append('<span class="%s">%s</span>' % (cls, html.escape(piece)) if cls else html.escape(piece))
    return ["".join(line) for line in lines]


def fenced_block(match):
    # A fenced code block in a README with a language: the same colours as the code files.
    # Shell commands get their own colouring; a Python example shows each "-> result" as plain output.
    language, code = match.group(1), html.unescape(match.group(2))
    if language in ("sh", "bash", "shell"):
        lines = [shell_line(line) for line in code.split("\n")]
    elif language == "python":
        lines = call_example_lines(code)
    else:
        lines = colour_lines(code, language)
    wrap = ' class="wrap"' if language == "text" else ""  # a prompt is prose: wrap it, copy it unchanged
    return '<pre tabindex="0"%s><code class="language-%s">%s</code></pre>' % (wrap, language, "\n".join(lines))


SHELL_WORDS = {"if", "then", "else", "elif", "fi", "for", "in", "do", "done", "while", "case", "esac", "export", "exit"}
SHELL_TOKEN = re.compile(r"""\s+|'[^']*'|"(?:\\.|[^"\\])*"|[^\s'"]+""")


def shell_line(line):
    # One line of shell: the command in bold, flags green, variables blue, values and quoted text red,
    # comments brown. Pygments leaves commands, flags and values uncoloured, which reads as a flat block.
    out, command_next, at = [], True, 0  # at: where this token starts in the line
    for token in SHELL_TOKEN.findall(line):
        assign = re.match(r"([A-Za-z_]\w*)=(.*)$", token)
        if token.startswith("#") and (at == 0 or line[at - 1] in " \t"):
            out.append('<span class="cm">%s</span>' % html.escape(line[at:]))
            break
        at += len(token)
        if token.isspace():
            out.append(token)
        elif token[0] in "'\"":
            out.append('<span class="st">%s</span>' % html.escape(token))
        elif token in SHELL_WORDS:
            out.append('<span class="kw">%s</span>' % token)
            command_next = token not in ("export", "exit", "in")
        elif assign:
            value = '<span class="st">%s</span>' % html.escape(assign.group(2)) if assign.group(2) else ""
            out.append('<span class="bi">%s</span><span class="op">=</span>%s' % (assign.group(1), value))
        elif token in ("|", "||", "&&", ";", ">", ">>", "<", "&") or re.match(r"\d?>&?\d?$", token):
            out.append('<span class="op">%s</span>' % html.escape(token))
            command_next = token in ("|", "||", "&&", ";", "&")
        elif command_next:
            out.append('<span class="fn">%s</span>' % html.escape(token))
            command_next = False
        elif token.startswith("-"):
            out.append('<span class="ty">%s</span>' % html.escape(token))
        elif token.isdigit():
            out.append('<span class="nu">%s</span>' % token)
        else:
            out.append(html.escape(token))
    return "".join(out)


def call_example_lines(code):
    # A Python example: calls in colour, and each "-> result", with its indented lines, as plain output.
    codes, outputs, in_result = [], [], False
    for line in code.split("\n"):
        arrow = re.search(r"(^|\s)->(\s|$)", line)
        if in_result and (line[:1] in (" ", "\t") or not line.strip()) and not (arrow and arrow.start() > 0
                                                                                  and line[:arrow.start()].strip()):
            codes.append("")
            outputs.append(line)
            continue
        in_result = bool(arrow)
        split = arrow.start() if arrow else len(line)
        codes.append(line[:split])
        outputs.append(line[split:])
    coloured = colour_lines("\n".join(codes), "python")
    return [c + ('<span class="out">%s</span>' % html.escape(o) if o else "") for c, o in zip(coloured, outputs,
                                                                                               strict=True)]


def code_block(path):
    text = path.read_text()
    lines = text.count("\n") + (0 if text.endswith("\n") else 1)
    name = html.escape(path.name)
    return ('<details class="code %s"><summary><b>%s</b> <span class="meta">%s, %d lines</span><span class="acts">'
            '<button class="copy">Copy</button> <a href="%s" download>download</a> <a href="%s.html">view</a></span></summary>'
            '<pre tabindex="0"><code>%s</code></pre></details>' % (LANG_CLASS.get(path.suffix, ""), name,
                                                      LANGUAGES[path.suffix], lines, name, name,
                                                      "\n".join(colour_lines(text, path.suffix))))


def verified_block(d):
    # The results: the scripted cases, then one row per real model with each case's runs passed and, from the run
    # log, what happened when a run failed. The three languages are one count unless they disagree.
    v = d / "VERIFIED"
    if not v.exists():
        return '<p class="tagdraft"><b>Tests not passing yet.</b> This page is a draft until the tests pass in all three languages.</p>'
    text = v.read_text()
    line = next((l for l in text.splitlines() if l.startswith("scripted: ")), "")
    scripted = dict((lang, (int(a), int(b))) for lang, a, b in re.findall(r"(python|typescript|rust) (\d+)/(\d+)", line))
    blocks = sorted(live_blocks(d), key=model_rank)
    cases = []
    for block in blocks:
        cases += [c for c in block_cases(block) if c not in cases]
    out = ['<p><b>Scripted model:</b> A fake model plays back fixed replies. Each language must return exactly the expected '
           'result and send exactly the expected requests. <b>Real models:</b> The same function runs several times on small '
           'local models; the check is on what the function did, not on the wording.</p>']
    if len(cases) == 1:
        out.append('<p class="cap">Real-model case: <i>%s</i>. Each cell counts the runs that passed.</p>'
                   % html.escape(cases[0]))
    head = "".join('<th scope="col">%s</th>' % ("Runs passed" if len(cases) == 1 else
                                                 'Case %d<br><i class="cn">%s</i>' % (n + 1, html.escape(c)))
                   for n, c in enumerate(cases)) or '<th scope="col">Result</th>'
    body = ('<tbody class="grp"><tr><th scope="row">Scripted cases</th><td class="%s" colspan="%d">%s</td>%s</tr>'
            '</tbody>'
            % ("pass" if scripted and all(a == b for a, b in scripted.values()) else "fail", max(len(cases), 1),
               scripted_words(scripted), "<td></td>" if cases else ""))
    body += "<tbody>%s</tbody>" % "".join(model_row(d, block, cases) for block in blocks)
    out.append('<div class="lswrap"><table class="res"><thead><tr><th scope="col">%s</th>%s%s</tr></thead>'
               '%s</table></div>'
               % ("Model" if blocks else "", head,
                  '<th scope="col" class="whyh">What happened</th>' if blocks else "", body))
    if not blocks:
        out.append('<p class="cap">Real models: none needed. This function never calls a model.</p>'
                   if not json.loads((d / "test" / "scenarios.json").read_text()).get("live") else
                   '<p class="cap">Real models: not run yet.</p>')
    else:
        out.append('<p class="cap">%s</p>' % html.escape(run_setup(blocks)))
        rel = d.relative_to(ROOT).as_posix()
        out.append('<p class="cap"><b>On your model:</b> <code>python3 tools/run_tests.py --live --runs 3 --lang py '
                   '%s</code> '
                   'runs these cases on your own server and keeps every request and reply with '
                   '<code>--log-dir runs</code> '
                   '(<a href="../../#test-it-with-your-own-model">how to point it at your server</a>).</p>' % rel)
    if any(block_stale(d, b) for b in blocks):
        out.append('<p class="cap">* Run on an earlier version of the code. The scripted cases are always for the '
                   'code on this page; real-model runs are repeated only when a model is at hand.</p>')
    skips = rust_skips(d)
    if skips:
        out.append('<p class="cap">Not run in Rust, because Rust\'s types cannot hold such input (a negative number, '
                   'or a value of the wrong type): %s.</p>' % "; ".join("<i>%s</i>" % html.escape(n) for n in skips))
    out.append('<p class="cap">Cases: <a href="test/scenarios.json.html">test/scenarios.json</a>. '
               'Run them: <code>python3 tools/run_tests.py %s</code></p>' % d.relative_to(ROOT).as_posix())
    return "\n".join(out)


def block_cases(block):
    # {case: {language: (passed, runs)}} from one live block of VERIFIED, cases in the order recorded.
    cases = {}
    for m in re.finditer(r"^\s+(python|typescript|rust)\s+(\d+)/(\d+)\s+(.*)$", block, re.M):
        cases.setdefault(m.group(4), {})[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return cases


def scripted_words(scripted):
    # "37 of 37 in each language", or each language's count when they differ.
    if not scripted:
        return "-"
    if len(set(scripted.values())) == 1 and len(scripted) == 3:
        a, b = next(iter(scripted.values()))
        return "%d of %d in each language" % (a, b)
    names = {"python": "Python", "typescript": "TypeScript", "rust": "Rust"}
    return ", ".join("%s %d of %d" % (names[k], a, b) for k, (a, b) in scripted.items())


def model_row(d, block, cases):
    # One results row: the model (linked to the file tested), its log, each case's count, and what happened.
    name = re.match(r"live: (\S+)", block).group(1)
    stem = re.sub(r"\.gguf$", "", name)
    log_path = d / "test" / "runs" / (stem + ".json")
    log = json.loads(log_path.read_text()) if log_path.exists() else None
    source = model_sources().get(name)
    label = html.escape(model_name(block)) + (" *" if block_stale(d, block) else "")
    if source:
        label = '<a href="https://huggingface.co/%s/blob/%s/%s">%s</a>' % (source[1], source[2], source[3], label)
    if log:
        label += ' <a class="small" href="test/runs/%s.json.html">log</a>' % html.escape(stem)
    counts, reasons = block_cases(block), []
    cells = ""
    for n, case in enumerate(cases):
        by_lang = counts.get(case)
        case_tag = ' data-c="%s"' % ("Case %d" % (n + 1) if len(cases) > 1 else "Runs passed")  # phones show it
        if not by_lang:
            cells += "<td%s>not run</td>" % case_tag
            continue
        passed, runs = sum(a for a, _ in by_lang.values()), sum(b for _, b in by_lang.values())
        cls = "pass" if passed == runs else "part" if passed else "fail"
        same = len(set(by_lang.values())) == 1
        a, b = next(iter(by_lang.values()))
        names = {"python": "Python", "typescript": "TypeScript", "rust": "Rust"}
        words = "%d of %d" % (a, b) if same else ", ".join(
            "%s %d of %d" % (names[k], x, y) for k, (x, y) in by_lang.items())
        cells += '<td class="%s"%s>%s</td>' % (cls, case_tag, words)
        if passed < runs:
            why = failure_reason(log, case) if log else ""
            reasons.append(("<i>Case %d.</i> " % (n + 1) if len(cases) > 1 else "") + (why or "Failed."))
    if not reasons:
        happened = "Passed every run."
    elif not log:
        happened = "Counts only; this run was made before logs were kept."
    else:
        happened = " ".join(reasons)
    return ('<tr><th scope="row" class="%s">%s</th>%s<td class="why">%s</td></tr>'
            % (family_class(family_of(name)[0]), label, cells, happened))


def failure_reason(log, case):
    # The most common reason a run of this case failed, in words, from the run log.
    reasons = {}
    for run in log.get("runs", []):
        if run.get("case") == case and not run.get("passed"):
            why = run_reason(run)
            reasons[why] = reasons.get(why, 0) + 1
    if not reasons:
        return ""
    text = max(reasons, key=reasons.get)
    others = len(reasons) - 1
    more = " Other runs failed in %d other way%s; see the log." % (others, "" if others == 1 else "s") if others else ""
    return text + more


def run_reason(run):
    # One failed run in words: a model that never called the tool it was given, or the check that failed.
    calls = run.get("calls") or []
    offered = any(isinstance(c.get("request"), dict) and c["request"].get("tools") for c in calls)
    called = any('"tool_calls"' in json.dumps(c.get("reply")) and not re.search(r'"tool_calls": (null|\[\])',
                 json.dumps(c.get("reply"))) for c in calls)
    if offered and not called:
        return "The model never called a tool; it answered in text."
    return check_words(run.get("failure") or "")


def check_words(message):
    # A failed check from tools/run_tests.py ("result.answer contains \"8443\" failed (got ...)") as a sentence.
    def clip(value):
        return "<code>%s</code>" % html.escape(value if len(value) <= 80 else value[:77] + "...")
    m = re.match(r"^(\S+) (\w+) (.*) failed \(got (.*)\)$", message, re.S)
    if m:
        path, op, want, got = m.groups()
        field = clip(path[7:] if path.startswith("result.") else path)
        phrase = {"equals": "was not what the case expects", "not_equals": "should differ from " + clip(want),
                  "contains": "should contain " + clip(want), "contains_i": "should contain " + clip(want),
                  "not_contains": "should not contain " + clip(want), "matches": "should match " + clip(want),
                  "lte": "should be at most " + clip(want), "gte": "should be at least " + clip(want),
                  "len_lte": "should have at most %s items" % clip(want),
                  "len_gte": "should have at least %s items" % clip(want),
                  "len_equals": "should have exactly %s items" % clip(want), "absent": "should be absent"}.get(op, op)
        return "The result's %s %s; it was %s." % (field, phrase, clip(got))
    m = re.match(r"^(\S+): not present$", message)
    if m:
        return "The result has no %s." % clip(m.group(1)[7:] if m.group(1).startswith("result.") else m.group(1))
    m = re.match(r"^driver returned an error: (.*)$", message, re.S)
    if m:
        return "The function returned the error %s." % clip(m.group(1))
    m = re.match(r"^timed out after (\d+)s$", message)
    if m:
        return "The run timed out after %s seconds." % m.group(1)
    return html.escape(message[:160]) or "Failed."


def run_setup(blocks):
    # "llama.cpp b13368-...; context 16384 tokens; temperature 0, ...; 2026-12-07 to 2026-12-18" over all the rows.
    notes = [dict(m.groups() for m in re.finditer(r"^\s+(settings|date|server|n_ctx): (.*)$", b, re.M)) for b in blocks]
    servers = sorted({n.get("server", "") for n in notes} - {""})
    dates = sorted({n.get("date", "")[:10] for n in notes} - {""})
    ctx = sorted({n.get("n_ctx", "") for n in notes} - {""})
    settings = sorted({n.get("settings", "") for n in notes} - {""})
    when = dates[0] if len(dates) == 1 else "%s to %s" % (dates[0], dates[-1]) if dates else ""
    return "; ".join(x for x in (" and ".join(servers), "context %s tokens" % " or ".join(ctx) if ctx else "",
                                 " / ".join(settings), when) if x)


# ---- flowcharts -----------------------------------------------------------
# A fenced block marked `flowchart` is drawn as a plain black-and-white chart.
# One line per box, top to bottom:
#
#   start: NAME(arguments)                       rounded box
#   step: What happens                           rectangle
#   if: Question? | yes: end: Return early       diamond; the branch goes right, the other answer goes down
#   if: Question? | yes: step: Extra step        the side step joins the main line again below
#   if: Question? | yes: step: Retry | again     the side step goes back to the top of the loop
#   if: More items? | no: exit                   leaves the loop: continues after `again:`
#   loop:                                        the next box is the top of a loop
#   again:                                       arrow from the box above back to the top of the loop
#   end: Result                                  rounded box
FLOW_FONT = 'font-family="Times New Roman, Times, serif" font-size="15"'
MAIN_W, SIDE_W, SIDE_GAP, ROW_GAP, LINE_H = 250, 200, 58, 30, 18


FLOWS = []  # one entry per flowchart drawn, so each gets its own ids


def flow_parse(source):
    items = []
    for raw in source.split("\n"):
        line = html.unescape(raw).strip()
        m = re.match(r"(start|step|if|end|loop|again):\s*(.*)$", line)
        if not m:
            continue
        kind, rest = m.groups()
        item = {"kind": kind, "side": None, "back": False}
        if kind == "if":
            parts = [x.strip() for x in rest.split(" | ")]
            rest = parts[0]
            if len(parts) > 1:
                label, _, target = parts[1].partition(":")
                target = target.strip()
                if target == "exit":
                    item["side"] = {"label": label.strip(), "kind": "exit"}
                else:
                    side_kind, _, text = target.partition(":")
                    item["side"] = {"label": label.strip(), "kind": side_kind.strip(), "text": text.strip()}
                item["back"] = len(parts) > 2 and parts[2] == "again"
        item["text"] = rest
        items.append(item)
    return items


def flow_wrap(text, kind, side=False):
    import textwrap
    width = 20 if kind == "if" else (25 if side else 32)
    return textwrap.wrap(text, width) or [""]


def flow_text(x, y, lines, bold=False):
    top = y - (len(lines) - 1) * LINE_H / 2 + 5
    weight = ' font-weight="bold"' if bold else ""
    return "".join('<text x="%.1f" y="%.1f" text-anchor="middle"%s>%s</text>'
                   % (x, top + i * LINE_H, weight, html.escape(t)) for i, t in enumerate(lines))


# One colour per shape on every chart, light tints of the banner stripe so black text stays readable:
# green for the rounded start and end boxes, blue for steps, yellow for decisions.
FLOW_FILL = {"start": "#c9f0c2", "end": "#c9f0c2", "step": "#d4e2ff", "if": "#fff0a6"}


def flow_box(kind, cx, cy, w, h):
    fill = FLOW_FILL.get(kind, FLOW_FILL["step"])
    if kind == "if":
        return '<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s"/>' % (
            cx, cy - h / 2, cx + w / 2, cy, cx, cy + h / 2, cx - w / 2, cy, fill)
    rx = h / 2 if kind in ("start", "end") else 0
    return '<rect x="%.1f" y="%.1f" width="%d" height="%.1f" rx="%.1f" fill="%s"/>' % (
        cx - w / 2, cy - h / 2, w, h, rx, fill)


def flow_path(points, arrow=True):
    d = "M" + " L".join("%.1f %.1f" % p for p in points)
    return '<path d="%s" fill="none"%s/>' % (d, ' marker-end="url(#arr%d)"' % len(FLOWS) if arrow else "")


def flowchart_block(match):
    FLOWS.append(1)  # first, so this chart's arrows and its marker share one id
    items = flow_parse(match.group(1))
    has_loop = any(i["kind"] == "loop" for i in items)
    has_side = any(i["side"] and i["side"]["kind"] != "exit" for i in items)
    left = 44 if has_loop else 6
    cx = left + MAIN_W / 2
    side_left = left + MAIN_W + SIDE_GAP
    sx = side_left + SIDE_W / 2
    side_right = side_left + SIDE_W if has_side else left + MAIN_W + 10
    lane_up, lane_down = side_right + 20, side_right + 40
    shapes, lines, labels = [], [], []
    y = 8
    prev = None          # the main box above: (bottom y, down-label)
    loop_join = None     # y where arrows re-enter the top of the current loop
    exits = []           # loop exits waiting for the box after `again:`
    mark_loop = False
    width = side_right + 6
    for item in items:
        kind = item["kind"]
        if kind == "loop":
            mark_loop = True
            continue
        if kind == "again":
            if prev and loop_join is not None:
                bottom, label = prev
                lines.append(flow_path([(cx, bottom), (cx, bottom + 15), (20, bottom + 15), (20, loop_join), (cx - 1, loop_join)]))
                if label:
                    labels.append((cx - 7, bottom + 12, "end", label))
                y = bottom + 15 + ROW_GAP
            prev, loop_join = None, None
            continue
        text = flow_wrap(item["text"], kind)
        h = (46 + LINE_H * len(text)) if kind == "if" else (16 + LINE_H * len(text))
        side = item["side"]
        side_lines, side_h = [], 0
        if side and side["kind"] != "exit":
            side_lines = flow_wrap(side["text"], side["kind"], side=True)
            side_h = 16 + LINE_H * len(side_lines)
        row_h = max(h, side_h)
        cy = y + row_h / 2
        top, bottom = cy - h / 2, cy + h / 2
        if mark_loop:
            loop_join, mark_loop = top - 15, False
        # arrow into this box
        if prev:
            lines.append(flow_path([(cx, prev[0]), (cx, top)]))
            if prev[1]:
                labels.append((cx - 7, prev[0] + 12, "end", prev[1]))
        elif exits:
            join = top - 15
            for ex_y in exits:
                lines.append(flow_path([(left + MAIN_W, ex_y), (lane_down, ex_y), (lane_down, join), (cx, join), (cx, top)]))
            exits = []
            width = max(width, lane_down + 8)
        shapes.append(flow_box(kind, cx, cy, MAIN_W, h) + flow_text(cx, cy, text, bold=kind == "start"))
        down_label = ""
        if side:
            other = {"yes": "no", "no": "yes"}.get(side["label"], "")
            down_label = other
            labels.append((left + MAIN_W + 6, cy - 6, "start", side["label"]))
            if side["kind"] == "exit":
                exits.append(cy)
            else:
                lines.append(flow_path([(left + MAIN_W, cy), (side_left, cy)]))
                shapes.append(flow_box(side["kind"], sx, cy, SIDE_W, side_h) + flow_text(sx, cy, side_lines))
                if side["kind"] == "step" and item["back"] and loop_join is not None:
                    lines.append(flow_path([(side_left + SIDE_W, cy), (lane_up, cy), (lane_up, loop_join), (cx + 1, loop_join)]))
                    width = max(width, lane_up + 8)
                elif side["kind"] == "step":
                    join = y + row_h + 15
                    lines.append(flow_path([(sx, cy + side_h / 2), (sx, join), (cx + 1, join)]))
        prev = None if kind == "end" else (bottom, down_label)
        y += row_h + ROW_GAP
    height = y - ROW_GAP + 8
    ids = "flow%d-title flow%d-desc" % (len(FLOWS), len(FLOWS))
    said = []
    for item in items:
        side = item["side"]
        if item["kind"] == "if" and side:
            said.append("If %s (%s): %s." % (item["text"].rstrip("?").lower(), side["label"],
                                          "leave the loop" if side["kind"] == "exit" else side["text"].rstrip(".")))
        elif item["kind"] in ("loop", "again"):
            said.append("Repeat:" if item["kind"] == "loop" else "Go back to the start of the loop.")
        else:
            said.append(("Start: " if item["kind"] == "start" else "End: " if item["kind"] == "end" else "") + item["text"].rstrip(".") + ".")
    start = next((i["text"] for i in items if i["kind"] == "start"), "the function")
    words = ('<title id="%s">Flowchart of %s</title><desc id="%s">%s</desc>'
             % (ids.split()[0], html.escape(start), ids.split()[1], html.escape(" ".join(said))))
    svg = ('<svg class="flow" viewBox="0 0 %d %d" width="%d" role="img" aria-labelledby="%s" %s>%s'
           '<defs><marker id="arr%d" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" '
           'orient="auto">'
           '<path d="M0 1 L10 5 L0 9 z" fill="#000"/></marker></defs>'
           '<g stroke="#000" stroke-width="1.4">%s</g><g fill="#fff" stroke="#000" stroke-width="1.4">%s</g>'
           % (width, height, width, ids, FLOW_FONT, words, len(FLOWS), "".join(lines), ""))
    # shapes hold both outlines and text: outlines filled by shape (FLOW_FILL) with black stroke, text black
    body = ""
    for shape in shapes:
        outline, _, texts = shape.partition("<text")
        body += '<g fill="#fff" stroke="#000" stroke-width="1.4">%s</g>' % outline
        if texts:
            body += '<g fill="#111">%s</g>' % ("<text" + texts)
    for x, ly, anchor, label in labels:
        body += '<text x="%.1f" y="%.1f" text-anchor="%s" font-style="italic" font-size="13" fill="#111">%s</text>' % (
            x, ly, anchor, html.escape(label))
    return '<figure class="flowwrap">%s%s</svg></figure>' % (svg, body)


def algorithm_block(match):
    # ```algorithm ... ``` -> textbook-style pseudocode.
    lines = match.group(1).rstrip("\n").split("\n")
    out = []
    for i, line in enumerate(lines):
        code, sep, comment = line.partition("▷")
        if i == 0:
            code = '<span class="name">%s</span>' % code
        else:
            code = re.sub(KEYWORDS, r"<b>\1</b>", code)
        out.append(code + ("<i>▷%s</i>" % comment if sep else ""))
    return '<pre class="algo" tabindex="0">%s</pre>' % "\n".join(out)


def md_inline(text):
    # One line of Markdown as HTML, without the paragraph around it.
    return re.sub(r"^<p>|</p>$", "", markdown.markdown(text).strip())


def split_readme(text):
    # (title, first sentence, "Known as" names, the rest) of a README.
    lines = text.split("\n")
    title = lines[0][2:].strip() if lines[0].startswith("# ") else ""
    paras = "\n".join(lines[1:] if title else lines).strip("\n").split("\n\n", 2)
    if paras[0].startswith("#"):
        return title, "", "", "\n\n".join(paras)
    if len(paras) > 1 and paras[1].startswith("Known as:"):
        return title, paras[0], paras[1][len("Known as:"):].strip(), paras[2] if len(paras) > 2 else ""
    return title, paras[0], "", "\n\n".join(paras[1:])


def render_readme(d):
    # The four parts of a page built from README.md: header, contents line, article, previous/next bar.
    readme = d / "README.md"
    if not readme.exists():
        return "", "", "", ""
    title, lead, known, rest = split_readme(readme.read_text())
    rest = "\n" + re.sub(r"^Planned for this directory:.*\n?", "", rest, flags=re.M)  # shown as rows of the listing
    if "\n## How it works\n" not in rest:  # the three views of the algorithm share one section
        rest = (rest.replace("\n## Flowchart\n", "\n## How it works\n\n### Flowchart\n")
                .replace("\n## Algorithm\n", "\n### Algorithm\n").replace("\n## Pseudocode\n", "\n### Pseudocode\n"))
    body = link_functions(render_text(rest, d), d)
    # Flowchart and numbered steps sit side by side on a wide screen.
    body = re.sub(r"<h3>Flowchart</h3>(.*?)<h3>Algorithm</h3>(.*?)(?=<h3>Pseudocode</h3>)",
                  r'<div class="fa"><div class="fig"><h3>Flowchart</h3>\1</div><div class="col"><h3>Algorithm</h3>\2</div></div>',
                  body, count=1, flags=re.S)
    body = re.sub(r"\{(lines? [0-9][0-9, \u2013-]*)\}", lambda m: '<span class="ln">%s</span>' % m.group(1).replace("-", "\u2013"), body)
    body, contents = number_sections(decisions(body))
    if (d / "llms.txt").exists():
        body += ('<p class="small">For AI assistants: the full detail of this page is in <a href="llms.txt">llms.txt</a>, '
                 'and the page as plain text is in <a href="index.md">index.md</a>.</p>')
    date = content_date(d)
    facts = [("Known as", md_inline(known))] if known else []
    if tested_text(d):
        details = ' (<a href="#how-it-was-tested">details</a>)' if 'id="how-it-was-tested"' in body else ""
        facts.append(("Tested", tested_text(d) + details))
    works, named_by = relations(d)
    if works:
        facts.append(("Works with", function_links(works)))
    if named_by:
        facts.append(("Named by", function_links(named_by)))
    if facts:  # a group page has no facts of its own; its date goes in the line under the listing
        facts.append(("Updated", '<time datetime="%s">%s</time> by <a href="https://shreyanbasuray.com/" rel="author">'
                                 'Shreyan Basu Ray</a>' % (date, date)))
    header = ('<header class="phead"><h1>%s</h1>%s%s</header>'
              % (html.escape(title or d.name), '<p class="lead">%s</p>' % md_inline(lead) if lead else "",
                 '<dl class="facts">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % f for f in facts) if facts else ""))
    article = '<article class="readme%s">%s</article>' % (" num" if contents else "", body) if body.strip() else ""
    return header, contents, article, neighbours(d)


INTEGRATION = {}  # function directory -> the functions its llms.txt Integration section names, filled once


def relations(d):
    # (functions d's Integration notes name, functions whose notes name d). A mention is a path
    # (02-context/compact), a name in backticks (`compact`, `session_resume`) or a call in code (auto_compact(...)).
    if not INTEGRATION:
        dirs = [f for f in sorted(ROOT.glob("0*/*")) if is_function_dir(f) and (f / "llms.txt").exists()]
        for f in dirs:
            notes = (f / "llms.txt").read_text().partition("\n## Integration")[2].partition("\n## ")[0]
            INTEGRATION[f] = [g for g in dirs if g != f and mentions(notes, g)]
    return INTEGRATION.get(d, []), [f for f, named in INTEGRATION.items() if d in named]


def mentions(notes, g):
    stem = re.escape(g.name.replace("-", "_"))
    path = re.escape(g.relative_to(ROOT).as_posix())
    return re.search(r"%s\b|`(%s|%s)(`|\()|\b%s\(" % (path, re.escape(g.name), stem, stem), notes) is not None


def function_links(dirs):
    # Links to other function pages, each with its description as the tooltip, from a page two levels down.
    return " &middot; ".join('<a href="../../%s/" title="%s">%s</a>' % (
        g.relative_to(ROOT).as_posix(), html.escape(re.sub(r"<[^>]+>", "", row_text(g))), html.escape(g.name))
        for g in dirs)


def decisions(body):
    # "Key decisions" bullets of the form **Question?** answer become a question-and-answer list.
    m = re.search(r"<h2>Key decisions</h2>.*?(<ul>.*?</ul>)", body, re.S)
    items = re.findall(r"<li>\s*<strong>(.*?)</strong>\s*(.*?)</li>", m.group(1), re.S) if m else []
    if not items or len(items) != m.group(1).count("<li>"):
        return body
    return body[:m.start(1)] + '<dl class="qa">%s</dl>' % "".join("<dt>%s</dt><dd>%s</dd>" % i for i in items) + body[m.end(1):]


def number_sections(body):
    # Give every section an address and a way back up; return the body and the "On this page" line.
    links = []
    def mark(m):
        slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"<[^>]+>", "", m.group(1)).lower()).strip("-")
        links.append('<a href="#%s">%d&nbsp;%s</a>' % (slug, len(links) + 1, m.group(1).replace(" ", "&nbsp;")))
        return ('<div class="sec"><h2 id="%s">%s</h2><a class="up" href="#contents">&uarr;&nbsp;contents</a></div>'
                % (slug, m.group(1)))
    if body.count("<h2>") < 3:
        return body, ""
    body = re.sub(r"<h2>(.*?)</h2>", mark, body)
    return body, ('<nav class="toc" id="contents" aria-label="On this page"><b>On this page:</b> '
                  '<span aria-hidden="true">[&nbsp;</span>%s<span aria-hidden="true">&nbsp;]</span></nav>'
                  % ' <span class="sep" aria-hidden="true">|</span> '.join(links))


def live_blocks(d):
    # One block of VERIFIED per model that ran real-model cases. A block with no case lines is skipped:
    # a function that never calls a model has nothing to pass or fail.
    v = d / "VERIFIED"
    blocks = re.split(r"\n(?=live: )", v.read_text()) if v.exists() else []
    return [b for b in blocks if b.startswith("live: ") and re.search(r"^\s+\w+\s+\d+/\d+\s", b, re.M)]


def real_models(d):
    # (models on which every real-model case passed, models tried), from the VERIFIED file.
    blocks = live_blocks(d)
    return sum(block_passed(block) for block in blocks), len(blocks)


def block_passed(block):
    return all(a == b for a, b in re.findall(r"^\s+\w+\s+(\d+)/(\d+)\s", block, re.M))


def family_of(model_file):
    # "Llama-3.2-1B-Instruct-Q4_K_M.gguf" -> ("Llama-3.2", "1B"). A name with no family gives ("", name).
    base = re.sub(r"-(Instruct|it)$", "", re.sub(r"-Q\d\w*\.gguf$", "", model_file))
    family, _, size = base.rpartition("-")
    return family, size


def model_name(block):
    # "Qwen3.5-4B-Q4_K_M.gguf" -> "Qwen3.5 4B", the way the front page names models.
    family, size = family_of(re.match(r"live: (\S+)", block).group(1))
    return "%s %s" % (family, size) if family else size


# The colour profile: each colour means one thing on every page (the CSS has the colours).
LANG_CLASS = {".py": "lang-py", ".ts": "lang-ts", ".rs": "lang-rs"}
SECTION_KIND = {"what-this-is": "k-info", "how-it-is-tested": "k-ok", "what-is-not-tested": "k-warn",
                "test-it-with-your-own-model": "k-ok", "for-ai-assistants-and-coding-agents": "k-ai",
                "security-fixes": "k-bad", "licence": "k-plain"}


def group_class(name):
    # A group folder "05-tools" -> "g5": its colour on its listing rows and on every page inside it.
    m = re.match(r"0(\d)-", name)
    return "g" + m.group(1) if m else ""


def family_class(family):
    # "DeepSeek-R1-Distill-Qwen" -> "m-deepseek": the family's colour on its chip and in every results table.
    m = re.match(r"[A-Za-z]+", family)
    return "m-" + m.group(0).lower() if m else ""


def block_stale(d, block):
    # True when this real-model run was made on other code than the files now in the directory.
    m = re.search(r"^  source: ([0-9a-f]{12})$", block, re.M)
    return not m or m.group(1) != source_hash(d)


def joined(names):
    # "Qwen3.5 2B, 4B and 9B" when every name is of one family, else the full names.
    families = {n.rpartition(" ")[0] for n in names}
    if len(names) > 1 and len(families) == 1 and "" not in families:
        names = [names[0]] + [n.rpartition(" ")[2] for n in names[1:]]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def models_text(d):
    # "every case passed on Qwen3.5 4B and Qwen3.5 9B, at least one failed on Qwen3.5 2B", naming every model.
    blocks = sorted(live_blocks(d), key=model_rank)
    good = [model_name(b) for b in blocks if block_passed(b)]
    bad = [model_name(b) for b in blocks if not block_passed(b)]
    parts = (["every case passed on " + joined(good)] if good else []) + \
            (["at least one failed on " + joined(bad)] if bad else [])
    stale = sum(block_stale(d, b) for b in blocks)
    if stale:
        parts.append("%s on an earlier version of the code" % ("that run was" if len(blocks) == 1 else
                                                               "all those runs were" if stale == len(blocks) else
                                                               "one of those runs was" if stale == 1 else
                                                               "%d of those runs were" % stale))
    return "; ".join(parts)


def rust_skips(d):
    # Names of the scripted cases that do not run in Rust, whose types cannot even hold their input.
    spec = json.loads((d / "test" / "scenarios.json").read_text())
    return [c["name"] for c in spec.get("scenarios", []) if "rs" not in c.get("langs", ["rs"])]


def models_line():
    # "Real models tested: Qwen3.5 2B, 4B and 9B · ...", from every VERIFIED file, so it updates after each run.
    # Each chip is one model family; each size links to the exact file tested, on Hugging Face (tools/models.tsv).
    names, order, families, files = model_families()
    sources = model_sources()
    if not families:
        return ""
    parts = []
    for f in order:
        links = [model_link(z, sources.get(files[(f, z)])) for z in families[f]]
        joined = links[0] if len(links) == 1 else ", ".join(links[:-1]) + " and " + links[-1]
        parts.append('<span class="chip %s">%s %s</span>' % (family_class(f), html.escape(f), joined))
    quant = " All 4-bit (Q4_K_M), run on llama.cpp." if all("Q4_K_M" in n for n in names) else ""
    return ('<p class="models"><b>Real models tested:</b> %s%s</p>' % (" ".join(parts), quant) +
            '<p class="models"><b>Tested column:</b> <i>pass</i> means every scripted case passes in Python, TypeScript '
            'and Rust. <i>3/5 models</i> means 3 of the 5 models tried on that function passed every real-model case. '
            'Each function was tried on its own set of models, named on its page with any failures.</p>')


@functools.cache
def model_families():
    # (every live model name, families in chip order, {family: sizes, smallest first}, {(family, size): file}).
    # Families with the most sizes come first, then the most runs; the results tables use the same order.
    names = [re.match(r"live: (\S+)", b).group(1) for v in sorted(ROOT.glob("0*/*/VERIFIED")) for b in live_blocks(v.parent)]
    counts, files = {}, {}
    for name in names:
        family, size = family_of(name)
        counts.setdefault(family, {})[size] = counts.get(family, {}).get(size, 0) + 1
        files[(family, size)] = name
    order = sorted(counts, key=lambda f: (-len(counts[f]), -sum(counts[f].values())))
    sizes = {f: sorted(counts[f], key=lambda z: float(re.sub(r"[^\d.]", "", z) or 0)) for f in order}
    return names, order, sizes, files


def model_rank(block):
    # Where a live block's model sits in the chip order, so every results table lists models the same way.
    _, order, sizes, files = model_families()
    ranked = [files[(f, z)] for f in order for z in sizes[f]]
    name = re.match(r"live: (\S+)", block).group(1)
    return ranked.index(name) if name in ranked else len(ranked)


def finder(entries):
    # Data for the search and model filter above the front-page listing. The script builds the controls, so without
    # JavaScript the page is unchanged. Each row: its words to search, its "Known as" line, and per-model results.
    _, order, sizes, files = model_families()
    models = [files[(f, z)] for f in order for z in sizes[f]]
    rows = {}
    for g in [e for e in entries if e.is_dir() and visible(e)]:
        for c in [c for c in sorted(g.iterdir()) if c.is_dir() and visible(c) and (c / "README.md").exists()]:
            known = split_readme((c / "README.md").read_text())[2].replace("`", "")
            blocks = {re.match(r"live: (\S+)", b).group(1): b for b in live_blocks(c)} if is_function_dir(c) else {}
            has_live = is_function_dir(c) and bool(json.loads((c / "test" / "scenarios.json").read_text()).get("live"))
            results = {}
            for m in models:
                b = blocks.get(m)
                results[m] = ("pass" if block_passed(b) else "fail") if b else "try" if has_live else "none"
            rows["%s/%s" % (g.name, c.name)] = {
                "words": " ".join((c.name, re.sub(r"<[^>]+>", "", row_text(c)), g.name,
                                   first_sentence(g / "README.md"))).lower(),
                "known": known, "known_lc": known.lower(), "r": results}
    names = {m: model_name("live: " + m) for m in models}
    fam = {m: family_class(family_of(m)[0]) for m in models}  # the colour square in the Model menu
    data = {"models": models, "names": names, "fam": fam, "rows": rows}
    return '<script type="application/json" id="fdata">%s</script>' % json.dumps(data).replace("</", "<\\/")


def model_sources():
    # {local file name: (sha256, repository, revision, file name there)} from tools/models.tsv.
    path = ROOT / "tools" / "models.tsv"
    lines = path.read_text().splitlines() if path.exists() else []
    rows = [row.split("\t") for row in lines if row and not row.startswith("#")]
    return {r[0]: tuple(r[1:5]) for r in rows if len(r) == 5}


def model_link(size, source):
    # One size in a chip: a link to the tested file on Hugging Face, whose page shows its SHA-256.
    if not source:
        return html.escape(size)
    sha, repo, rev, remote = source
    url = "https://huggingface.co/%s/blob/%s/%s" % (repo, rev, remote)
    return '<a href="%s" title="Download from Hugging Face. SHA-256 %s" aria-label="%s on Hugging Face">%s</a>' % (
        html.escape(url), sha, html.escape(remote), html.escape(size))


def tested_text(d):
    # "37 of 37 scripted cases in each language. Every real-model case passed on ...; at least one failed on ...",
    # or "" when there are no results.
    v = d / "VERIFIED"
    line = re.search(r"^scripted: (.+?)\s*\(", v.read_text(), re.M) if v.exists() else None
    if not line:
        return ""
    found = re.findall(r"(python|typescript|rust) (\d+)/(\d+)", line.group(1))
    scripted = dict((k, (int(a), int(b))) for k, a, b in found)
    if len(set(scripted.values())) == 1 and len(scripted) == 3:
        text = "%d of %d scripted cases in each language" % next(iter(scripted.values()))
    else:
        names = {"python": "Python", "typescript": "TypeScript", "rust": "Rust"}
        parts = ["%s %d of %d" % (names[k], a, b) for k, (a, b) in scripted.items()]
        text = ", ".join(parts[:-1]) + " and " + parts[-1] + " scripted cases"
    skips = len(rust_skips(d))
    if skips:
        text += " (Rust leaves out %d case%s its types rule out)" % (skips, "" if skips == 1 else "s")
    models = models_text(d).replace("every case passed", "every real-model case passed", 1) if live_blocks(d) else ""
    return html.escape(text + (". " + models[0].upper() + models[1:] if models else ""))


def pages_in(group):
    return [c for c in sorted(group.iterdir()) if c.is_dir() and visible(c) and (c / "README.md").exists()]


def neighbours(d):
    # The bar at the foot of a page: previous, up, next, in listing order.
    parts = d.relative_to(ROOT).parts
    if len(parts) == 2:
        row = pages_in(d.parent)
    elif len(parts) == 1:
        row = [g for g in sorted(ROOT.iterdir()) if g.is_dir() and visible(g) and g.name != "tools" and (g / "README.md").exists()]
    else:
        return ""
    if d not in row:
        return ""
    i = row.index(d)
    def link(c):
        return '<a href="../%s/" title="%s">%s/</a>' % (c.name, html.escape(first_sentence(c / "README.md").replace("`", "")), c.name)
    out = ['&larr; Previous: ' + link(row[i - 1])] if i > 0 else []
    out.append('Up: <a href="../">%s</a>' % ("/" + "/".join(parts[:-1]) + ("/" if len(parts) > 1 else "")))
    out += ['Next: ' + link(row[i + 1]) + ' &rarr;'] if i < len(row) - 1 else []
    return '<nav class="pn" aria-label="Previous and next">%s</nav>' % ' <span class="sep">|</span> '.join(out)


@functools.lru_cache(maxsize=None)
def function_paths():
    # name -> site path, for every group and every page in it ("compact", "02-context/compact", "02-context").
    out = {}
    for g in sorted(ROOT.iterdir()):
        if g.is_dir() and visible(g) and g.name != "tools" and (g / "README.md").exists():
            out[g.name] = g.name + "/"
            for c in pages_in(g):
                out[c.name] = out[g.name + "/" + c.name] = g.name + "/" + c.name + "/"
    return out


def link_functions(body, d):
    # The first time a page names another function in `code`, link it. Never inside code blocks, links or headings.
    here = d.relative_to(ROOT).as_posix() + "/"
    up, done = "../" * len(d.relative_to(ROOT).parts), set()
    def link(m):
        target = function_paths().get(m.group(1))
        if not target or target == here or target in done:
            return m.group(0)
        done.add(target)
        return '<a href="%s%s">%s</a>' % (up, target, m.group(0))
    pieces = re.split(r"(<pre.*?</pre>|<a .*?</a>|<h[1-6].*?</h[1-6]>|<details.*?</details>|<svg.*?</svg>)", body, flags=re.S)
    return "".join(x if x.startswith("<") and not x.startswith("<code") and re.match(r"<(pre|a |h[1-6]|details|svg)", x)
                   else re.sub(r"<code>([^<]+)</code>", link, x) for x in pieces)


def markdown_page(d, url, date):
    # The page as one plain Markdown file, for AI readers: code and test results filled in, links absolute.
    text = (d / "README.md").read_text()
    stem = d.name.replace("-", "_")
    files = [d / (stem + s) for s in LANGUAGES if (d / (stem + s)).exists()]
    code = "\n\n".join("### %s\n\n```%s\n%s\n```" % (f.name, LANGUAGES[f.suffix].lower(), f.read_text().rstrip()) for f in files)
    results = "```\n%s\n```" % (d / "VERIFIED").read_text().rstrip() if (d / "VERIFIED").exists() else "Not yet tested."
    logs = sorted((d / "test" / "runs").glob("*.json")) if (d / "test" / "runs").is_dir() else []
    if logs:
        results += "\n\nRun logs, with every request and reply: " + ", ".join(
            "%s%s/test/runs/%s" % (BASE_URL, "/" + d.relative_to(ROOT).as_posix(), f.name) for f in logs)
    text = text.replace("{{code}}", code).replace("{{verified}}", results)
    text = re.sub(r"==(.+?)==", r"\1", text)
    text = re.sub(r"\{(lines? [0-9][0-9, -]*)\}", r"(pseudocode \1)", text)
    text = re.sub(r"\]\((?!https?://|#|mailto:)([^)\s]+)\)",
                  lambda m: "](" + BASE_URL + posixpath.normpath(posixpath.join("/" + d.relative_to(ROOT).as_posix(), m.group(1)))
                  + ("/" if m.group(1).endswith("/") else "") + ")", text)
    title, _, rest = text.partition("\n")
    return "%s\n\n> %s\n\nSource: %s · Updated %s · Shreyan Basu Ray\n%s" % (title, DISCLAIMER, url, date, rest)


def render_text(text, d):
    # Markdown plus this site's extras: {{code}}, {{verified}}, flowcharts, pseudocode, ==highlight==.
    slots = {}
    if "{{code}}" in text:
        stem = d.name.replace("-", "_")
        files = [d / (stem + s) for s in LANGUAGES if (d / (stem + s)).exists()]
        if not files:
            files = sorted(p for p in d.iterdir() if p.suffix in LANGUAGES)
        slots["{{code}}"] = "\n".join(code_block(p) for p in files) or "<p>No code yet.</p>"
    if "{{verified}}" in text:
        slots["{{verified}}"] = verified_block(d)
    for i, key in enumerate(slots):
        text = text.replace(key, "\n\nSLOT%dSLOT\n\n" % i)
    body = markdown.markdown(text, extensions=["fenced_code", "tables", "sane_lists"])
    body = re.sub(r"<table>(.*?)</table>", r'<div class="lswrap"><table>\1</table></div>', body, flags=re.S)
    body = re.sub(r'<pre><code class="language-(?:algorithm|pseudocode)">(.*?)</code></pre>', algorithm_block, body, flags=re.S)
    body = re.sub(r'<pre><code class="language-([\w+-]+)">(.*?)</code></pre>', fenced_block, body, flags=re.S)
    body = re.sub(r'<pre[^>]*><code class="language-flowchart">(.*?)</code></pre>', flowchart_block, body, flags=re.S)
    body = body.replace("<pre><code>", '<pre tabindex="0"><code>')  # untagged blocks scroll too: reachable by keyboard
    # ==highlight==, which may contain `code`, but never an == inside code: code spans are set aside first.
    spans = re.findall(r"<code>.*?</code>", body, re.S)
    body = re.sub(r"<code>.*?</code>", "\0", body, flags=re.S)
    pieces = re.split(r"(<pre.*?</pre>)", body, flags=re.S)
    body = "".join(p if p.startswith("<pre") else re.sub(r"==([^\n]+?)==", r"<mark>\1</mark>", p) for p in pieces)
    body = re.sub("\0", lambda _: spans.pop(0), body)
    for i, key in enumerate(slots):
        body = body.replace("<p>SLOT%dSLOT</p>" % i, slots[key])
    return body


def ready_text(written, planned):
    # "12 functions ready", with the planned count only while some are still planned.
    return "%d functions ready" % written + (", %d planned" % planned if planned else "")


def planned_names(d):
    # The names on the README line "Planned for this directory: `a`, `b`".
    readme = d / "README.md"
    found = re.search(r"^Planned for this directory: (.+)$", readme.read_text(), re.M) if readme.exists() else None
    return re.findall(r"`([^`]+)`", found.group(1)) if found else []


def row(cls, kind, name, date, size, test, about, data_id=""):
    # One listing row. Columns: name, description, tested, last modified, and size where the listing has files.
    attr = ' data-id="%s"' % data_id if data_id else ""
    return ('<tr class="%s"%s><td class="i">%s</td><td class="n">%s</td><td class="d">%s</td><td class="t">%s</td>'
            '<td class="m">%s</td><td class="s">%s</td></tr>' % (cls, attr, kind, name, about, test, date, size))


def root_tree(entries):
    # The front page's listing: every group, and under it one row per function with what it does.
    rows, written, planned_total = [], 0, 0
    for p in entries:
        if not p.is_dir():
            about = "about this site, shown below the listing" if p.name == "README.md" else describe(p)
            link = p.name + ".html" if p.suffix in TEXT_SUFFIXES else p.name
            rows.append(row("g", "[TXT]", '<a href="%s">%s</a>' % (link, p.name), modified(p), size_text(p), "", about))
            continue
        inside = [c for c in sorted(p.iterdir()) if c.is_dir() and visible(c) and (c / "README.md").exists()]
        planned = planned_names(p)
        count = (' <span class="cnt">(%d ready%s)</span>' % (len(inside), ", %d planned" % len(planned) if planned else "")
                 if planned or inside else "")
        gc = group_class(p.name)
        rows.append(row(("g grp " + gc).strip(), "[DIR]", '<a href="%s/">%s/</a>' % (p.name, p.name),
                        content_date(p), "-", "", inline(first_sentence(p / "README.md")) + count, p.name))
        for n, c in enumerate(inside):
            last = n == len(inside) - 1 and not planned
            name = '<span class="tw">%s</span> <a href="%s/%s/">%s/</a>' % ("&boxur;&boxh;" if last else "&boxvr;&boxh;",
                                                                           p.name, c.name, c.name)
            rows.append(row(("f " + gc).strip(), "", name,
                            content_date(c), "-", tested(c, "%s/%s/" % (p.name, c.name)), row_text(c),
                            "%s/%s" % (p.name, c.name)))
        if planned:
            rows.append(row(("f soon " + gc).strip(), "",
                             '<span class="tw">&boxur;&boxh;</span> <i>planned</i>', "", "", "",
                               " &middot; ".join(html.escape(n) for n in planned)))
        if p.name != "tools":
            written, planned_total = written + sum(is_function_dir(c) for c in inside), planned_total + len(planned)
    return "\n".join(rows), written, planned_total


def build_dir(d):
    rel = d.relative_to(ROOT)
    parts = list(rel.parts)
    depth = len(parts)
    out = OUT / rel
    out.mkdir(parents=True, exist_ok=True)

    entries = sorted((p for p in d.iterdir() if visible(p)), key=lambda p: (p.is_file(), p.name.lower()))
    rows, alternates = [], ()
    if depth:
        rows.append(row("", "[DIR]", '<a href="../">../</a>', "", "-", "", ""))
    for p in entries:
        if p.is_dir():
            link, label, kind = p.name + "/", p.name + "/", "[DIR]"
        else:
            viewable = p.suffix in TEXT_SUFFIXES
            link, label, kind = (p.name + ".html" if viewable else p.name), p.name, "[TXT]" if viewable else "[   ]"
            if p.suffix in LANG_CLASS:
                kind = '<span class="%s">%s</span>' % (LANG_CLASS[p.suffix], kind)
        rows.append(row("", kind, '<a href="%s">%s</a>' % (html.escape(link), html.escape(label)), content_date(p),
                           size_text(p), tested(p, html.escape(link)), describe(p)))

    path_text = "/" + "/".join(parts) + ("/" if parts else "")
    head = ('<tr class="h"><th class="i"></th><th scope="col">Name</th><th class="d" scope="col">Description</th>'
            '<th class="t" scope="col">Tested</th><th class="m" scope="col">Last modified</th><th class="s" scope="col">Size</th></tr>')
    # The page's one h1 is the README's title (the banner's on the root); a directory with no README gets the path.
    tag = "nav" if (d / "README.md").exists() else "h1"
    index = '<%s class="index" aria-label="Breadcrumb">Index of %s</%s><hr>' % (tag, crumbs(parts, depth), tag)
    cls = ""
    if depth:
        # Apache's order: the header (title and summary) above the listing, the README's text below it.
        header, contents, article, pn = render_readme(d)
        group = any(p.is_dir() and is_function_dir(p) for p in entries)
        plain = "" if group else " plain"
        plain += "" if any(p.is_file() and p.name != "README.md" for p in entries) else " nosize"
        dirs = 1 + sum(p.is_dir() for p in entries)
        planned = planned_names(d)
        rows[dirs:dirs] = [row("soon", "[&nbsp;&nbsp;&nbsp;]", html.escape(n) + "/", "", "-", "", "planned, not written yet")
                           for n in planned]
        if not article:
            rows = [r.replace("the page shown below", "the text above this listing") for r in rows]
        foot = ""
        if group:
            written = sum(p.is_dir() and is_function_dir(p) for p in entries)
            foot = ('<address>%s &middot; updated <time datetime="%s">%s</time></address>'
                    % (ready_text(written, len(planned)), content_date(d), content_date(d)))
        cls = "wide" if group or not article else ""
        body = ('%s%s<div class="lswrap"><table class="ls%s">%s%s</table></div>%s%s%s%s'
                % (index, header, plain, head, "\n".join(rows), contents or "<hr>", article, foot, pn))
    else:
        # The front page: a short header, the whole tree, then the long text (README.md, split at the marker).
        text = re.sub(r"\A# .*\n", "", (d / "README.md").read_text())
        above, _, below = text.partition("<!-- listing -->")
        tree, written, planned = root_tree(entries)
        cls = "root"
        body = ('<div class="main">%s<p class="jump"><a href="#list">&darr; Jump to the functions</a></p>%s</div>'
                '<aside class="aside" aria-label="Other free sites by the author">%s</aside>'
                '<div class="list" id="list">%s'
                '<hr class="sep">'
                '<div class="lswrap"><table class="ls tree">%s%s</table></div><hr class="sep"></div><div class="after"><div class="readme" id="about">%s</div>'
                '<address>%s &middot; plain static HTML &middot; no tracking</address></div>'
                % (index, intro_panel(above, d), SIDE_BOXES, models_line() + finder(entries), head, tree,
                   below_sections(render_text(below, d)), ready_text(written, planned)))
        body += "<script>%s</script>" % FINDER_JS
        alternates = [("text/plain", BASE_URL + "/llms.txt", "Guide to this site for AI assistants")]
    about = first_sentence(d / "README.md").replace("`", "") or "The files in %s." % path_text
    title = HOME_TITLE if not depth else "%s: %s - %s" % (parts[-1], about, SITE_TITLE)
    if depth and about.startswith(parts[-1] + " "):
        title = "%s - %s" % (about.rstrip("."), SITE_TITLE)  # the sentence already starts with the name
    url, date = BASE_URL + path_text, content_date(d)
    has_page = (d / "README.md").exists()
    is_page = depth == 2 and has_page and d in pages_in(d.parent) and parts[0] != "tools"
    alternates = alternates if not depth else ()
    if not depth:
        site = {"@type": "WebSite", "@id": BASE_URL + "/#website", "name": SITE_TITLE, "url": BASE_URL + "/", "description": about,
                "inLanguage": "en-GB", "author": {"@id": PERSON_ID}, "publisher": {"@id": PERSON_ID}}
        parts_of = [{"@type": "TechArticle", "@id": BASE_URL + "/" + rel_path + "#article", "headline": name, "url": BASE_URL + "/" + rel_path}
                    for name, rel_path in sorted(function_paths().items()) if rel_path.count("/") == 2 and "/" not in name]
        graph = [site, PERSON, {"@type": "CollectionPage", "@id": url + "#page", "url": url, "name": title, "dateModified": date,
                                "isPartOf": {"@id": BASE_URL + "/#website"}, "hasPart": parts_of}]
    elif is_page:
        graph = function_graph(d, parts, url, about, date)
        (out / "index.md").write_text(markdown_page(d, url, date))
        alternates = [("text/markdown", url + "index.md", "This page as Markdown")]
        if (d / "llms.txt").exists():
            alternates.append(("text/plain", url + "llms.txt", "Full specification for AI assistants"))
    elif has_page:
        graph = [{"@type": "CollectionPage", "@id": url + "#page", "url": url, "name": title.rsplit(" - ", 1)[0], "description": about,
                  "inLanguage": "en-GB", "isPartOf": {"@id": BASE_URL + "/#website"}, "dateModified": date}, breadcrumb(parts)]
    else:
        graph = [breadcrumb(parts)]
    # A directory with no page of its own (test files, assets) is browsable but not worth a search result.
    hidden = depth > 0 and (not has_page or "test" in parts)
    head = head_tags(url, title, about, date, graph, hidden, alternates, "article" if depth else "website")
    cls = " ".join(c for c in (cls, group_class(parts[0]) if parts else "") if c)  # the group's colour, page-wide
    (out / "index.html").write_text(page(title, body, depth, "../" if depth else None, about, cls, head))

    for p in entries:
        if p.is_dir():
            build_dir(p)
        else:
            shutil.copy2(p, out / p.name)
            if p.suffix in PLAIN_TWINS:  # GitHub Pages serves .ts as video, .py and VERIFIED as binary
                shutil.copy2(p, out / (p.name + ".txt"))
            if p.suffix in TEXT_SUFFIXES:
                view = file_view(d, p, parts, depth, about)
                (out / (p.name + ".html")).write_text(file_view_page(d, p, parts, depth, path_text, view, about))


def intro_panel(text, d):
    # The front page's introduction: the lead sentence, then two columns split at <!-- column -->.
    lead, _, rest = text.strip().partition("\n\n")
    left, _, right = rest.partition("<!-- column -->")
    def heading(column):  # each column's bold first line is its heading, for screen readers too
        return re.sub(r"\A\s*<p><strong>(.*?)</strong></p>", r"<h2>\1</h2>", column, count=1)
    return ('<div class="hdr"><p class="lead">%s</p><div class="cols"><div>%s</div><div>%s</div></div></div>'
            % (md_inline(lead), heading(render_text(left, d)), heading(render_text(right, d))))


def below_sections(body):
    # The text below the front page's listing: each section gets an address, two to a row.
    parts = [s for s in re.split(r"(?=<h2>)", body) if s.strip()]
    out = []
    for n, s in enumerate(parts):
        slug = re.sub(r"[^a-z0-9]+", "-", re.sub(r"<[^>]+>", "", s[4:s.find("</h2>")]).lower()).strip("-")
        last_alone = n == len(parts) - 1 and len(parts) % 2  # an odd last section spans both columns
        kind = " ".join(c for c in ("wide" if last_alone else "", SECTION_KIND.get(slug, "")) if c)
        out.append('<section class="%s">%s</section>' % (kind,
                                                         s.replace("<h2>", '<h2 id="%s">' % slug, 1)))
    return '<div class="secs">%s</div>' % "".join(out)


def file_view(d, p, parts, depth, about):
    # One file with numbered lines. The numbers are drawn by CSS, so they are never selected or copied.
    text = p.read_text(errors="replace")
    lines = text.split("\n")[:-1] if text.endswith("\n") else text.split("\n")
    name = html.escape(p.name)
    what = "%s bytes." % p.stat().st_size
    langs = ""
    if p.suffix in LANGUAGES and "test" not in parts:
        summary = about[len(d.name) + 1:] if about.startswith(d.name + " ") else about  # "compact replaces ..." -> "replaces ..."
        summary = summary[3:] if summary.startswith("is ") else "which " + summary  # "is a tool" -> "a tool"
        what = ('%s version of <a href="./"><code>%s</code></a>, %s %d lines, %d bytes.'
                % (LANGUAGES[p.suffix], html.escape(d.name), inline(summary), len(lines), p.stat().st_size))
        same = [d / (p.stem + s) for s in LANGUAGES if (d / (p.stem + s)).exists()]
        if len(same) > 1:
            langs = '<p class="langs">Also in: %s</p>' % " &middot; ".join(
                '<b class="%s">%s</b>' % (LANG_CLASS[f.suffix], name) if f == p else
                '<a class="%s" href="%s.html">%s</a>' % (LANG_CLASS[f.suffix], html.escape(f.name), html.escape(f.name))
                for f in same)
    acts = '<span class="acts"><button class="copy">Copy</button><a href="%s" download>download</a></span>' % name
    coloured = colour_lines("\n".join(lines), p.suffix)
    numbered = "\n".join('<span class="l" id="L%d">%s</span>' % (i + 1, l) for i, l in enumerate(coloured))
    return ('<h1 class="index">%s</h1><hr><div class="fileview"><div class="fhead"><span class="what">%s</span>%s</div>%s'
            '<pre class="file"><code>%s</code></pre>'
            '<p class="fbot"><a href="#">&uarr;&nbsp;top</a> &middot; <button class="copy">Copy</button> &middot; '
            '<a href="%s" download>download</a> &middot; <a href="./">&larr;&nbsp;%s/</a></p></div>'
            % (crumbs(parts, depth, p.name), what, acts, langs, numbered, name, html.escape(d.name) if parts else ""))


def file_view_page(d, p, parts, depth, path_text, view, about):
    # The page that shows one file. Code files get their own title and description; test files stay out of search.
    url, date = BASE_URL + path_text + p.name + ".html", content_date(p)
    if p.suffix in LANGUAGES and "test" not in parts:
        lines = p.read_text().count("\n")
        title = "%s: %s in %s - %s" % (p.name, d.name, LANGUAGES[p.suffix], SITE_TITLE)
        desc = "%s source of %s, %d lines. %s" % (LANGUAGES[p.suffix], d.name, lines, about)
        code = {"@type": "SoftwareSourceCode", "@id": url + "#code", "name": p.name, "description": desc, "url": url,
                "programmingLanguage": LANGUAGES[p.suffix], "codeSampleType": "full solution", "author": {"@id": PERSON_ID},
                "dateModified": date,
                "isPartOf": {"@id": BASE_URL + path_text + "#article" if is_function_dir(d) else BASE_URL + "/#website"},
                "encoding": {"@type": "MediaObject", "contentUrl": BASE_URL + path_text + p.name + ".txt"}}
        head = head_tags(url, title, desc, date, [code, PERSON, breadcrumb(parts, p.name)])
    else:
        title = "%s%s - %s" % (path_text, p.name, SITE_TITLE)
        desc = "%s in %s: %s." % (p.name, path_text, re.sub(r"<[^>]+>", "", describe(p)) or "a file of this site")
        # README.md is the same text as its directory page, so that page is the one to index.
        same = BASE_URL + path_text if p.name == "README.md" else url
        hidden = "test" in parts or p.name in ("VERIFIED", "llms.txt")
        head = head_tags(same, title, desc, date, [breadcrumb(parts, p.name)], hidden)
    return page(title, view, depth, "./", desc, ("wide " + group_class(parts[0] if parts else "")).strip(), head)


def write_root_llms():
    # /llms.txt: every function by group, pointing at its own llms.txt. /llms-full.txt: all of those in one file.
    lines = ["# " + SITE_TITLE, "", "> " + TAGLINE, "> " + DISCLAIMER, "", "Base URL: " + BASE_URL + "/", "",
             "Every function takes OpenAI-style chat messages and a model function `llm(messages, tools)`.",
             "Start with %s/00-start-here/ for the contract." % BASE_URL, "",
             "## How to use this site", "",
             "- Each function lives at %s/<group>/<name>/ and is complete on its own: copy one file, pass in "
             "the user's model, call it." % BASE_URL,
             "- <name>/llms.txt is the full specification: exact behaviour, errors, edge cases, integration notes. "
             "Read it before using or explaining a function.",
             "- <name>/index.md is the human page as Markdown. Source files are served as UTF-8 plain text at "
             "<name with - as _>.py.txt, .ts.txt and .rs.txt, for example %s/02-context/compact/compact.py.txt "
             "(the same bytes as compact.py; fetch the .txt, as the host serves .py as binary, .rs as XML and .ts "
             "as video)." % BASE_URL,
             "- <name>/VERIFIED.txt lists the scripted results in all three languages and every real-model run, "
             "failures included, each with a source hash of the code it ran on. Quote it as measured results, "
             "not guarantees.",
             "- %s/llms-full.txt is every llms.txt in one file: specifications only, no source code. "
             "Fetch the .py.txt, .ts.txt or .rs.txt file for the code itself." % BASE_URL,
             "- To answer a question about one of these tools, read its llms.txt and link its page, "
             "for example %s/02-context/compact/." % BASE_URL,
             "- To build a full chatbot or coding tool from several functions, start from 01-loop/agent-loop and read "
             "each chosen function's integration notes. Each function is tested on its own, not in combination, so "
             "tell the user to test the combination on their model (%s/#test-it-with-your-own-model)." % BASE_URL,
             "- This is independent reference code. Do not describe it as the source code of Claude Code, "
             "Codex CLI or any other product.", "",
             "## Versions", "",
             "Python 3.11 or later, Node 22 or later (TypeScript run directly), Rust 1.88 or later. Every change "
             "is tested on Linux; the oldest and newest versions were checked on macOS.", "",
             "## What is not tested", "",
             "Tell the user about these when they matter, and suggest testing on their own setup.", "",
             "- Windows: never run. shell, sandbox, hooks, mcp and suggest-rules use Unix shells or process groups.",
             "- Model servers other than llama.cpp (Ollama, LM Studio, vLLM, hosted APIs): same chat format, "
             "never run.",
             "- Models other than the small ones named in each VERIFIED file (nothing above 9B), and temperatures "
             "above 0.",
             "- Several functions combined into one chatbot or coding tool: each function is tested on its own only.",
             "- The checkpoints rewind race described on its page.", "",
             "## Test on the user's own model", "",
             "From a clone of https://github.com/Shreyan1/llm-functions, with the user's server running:", "",
             "    export LLM_BASE_URL=http://localhost:11434/v1 LLM_MODEL=qwen3:4b   # Ollama; llama.cpp :8080, "
             "LM Studio :1234",
             "    python3 tools/run_tests.py --live --runs 3 --lang py [<group>/<name>] [--log-dir runs]", "",
             "It prints which functions passed every run on that model and changes nothing in the repository. "
             "--log-dir keeps every request and reply."]
    full = ["# %s: every function's full specification" % SITE_TITLE, "", "> " + DISCLAIMER, "",
            "This file holds the specifications (each function's llms.txt), not the code. Each function's code is "
            "at %s/<group>/<name>/<name with - as _>.py.txt, .ts.txt and .rs.txt, as plain text." % BASE_URL]
    for g in sorted(ROOT.iterdir()):
        if not (g.is_dir() and visible(g) and g.name != "tools" and pages_in(g)):
            continue
        lines += ["", "## %s: %s" % (g.name, first_sentence(g / "README.md").rstrip(".")), ""]
        for d in pages_in(g):
            rel = d.relative_to(ROOT).as_posix()
            target = "llms.txt" if (d / "llms.txt").exists() else "index.md"
            lines.append("- [%s](%s/%s/%s): %s" % (d.name, BASE_URL, rel, target, first_sentence(d / "README.md")))
            if (d / "llms.txt").exists():
                full += ["", "", "=" * 78, "%s/%s/" % (BASE_URL, rel), "=" * 78, "", (d / "llms.txt").read_text().rstrip()]
    lines += ["", "## Optional", "", "- [Everything in one file](%s/llms-full.txt): all of the above specifications together, "
              "without the source code" % BASE_URL]
    (OUT / "llms.txt").write_text("\n".join(lines) + "\n")
    (OUT / "llms-full.txt").write_text("\n".join(full) + "\n")


ROBOTS = """# LLM Functions: free reference code for building AI agents.
# Search engines and AI assistants are welcome to crawl, index, cite and learn from it.

User-agent: *
Allow: /

# Named for clarity. A crawler that matches a named group ignores the * group,
# so every named group below repeats "Allow: /".

# Search indexes
User-agent: Googlebot
User-agent: Bingbot
User-agent: OAI-SearchBot
User-agent: Claude-SearchBot
User-agent: PerplexityBot
Allow: /

# Fetches made when a person asks an assistant about a page
User-agent: ChatGPT-User
User-agent: Claude-User
User-agent: Perplexity-User
Allow: /

# Model training and non-Search Google AI use
User-agent: GPTBot
User-agent: ClaudeBot
User-agent: Google-Extended
Allow: /

Sitemap: %s/sitemap.xml
"""

# For hosts that read a _headers file (Netlify, Cloudflare Pages): code files are text, not video.
HEADERS = "".join("/*%s\n  Content-Type: %s; charset=utf-8\n" % (s, "text/markdown" if s == ".md" else "text/plain")
                  for s in (".ts", ".rs", ".py", ".txt", ".md", ".sh"))


def write_site_files():
    # robots.txt, sitemap.xml, 404.html and _headers.
    (OUT / "robots.txt").write_text(ROBOTS % BASE_URL)
    shutil.copy2(ROOT / "tools" / "assets" / "favicon.ico", OUT / "favicon.ico")  # browsers ask for /favicon.ico first
    urls = "".join("  <url><loc>%s</loc><lastmod>%s</lastmod></url>\n" % (html.escape(u), d) for u, d in sorted(set(INDEXED)))
    (OUT / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n'
                                     '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n%s</urlset>\n' % urls)
    (OUT / "_headers").write_text(HEADERS)
    body = ('<h1 class="index">Not Found</h1><hr><p>The requested URL was not found on this server.</p>'
            '<p>Try the <a href="/">index of /</a>, or the list of every function in <a href="/llms.txt">llms.txt</a>.</p>')
    missing = page("Not Found - " + SITE_TITLE, body, 1, None, "This page does not exist.", "",
                   '<meta name="robots" content="noindex">')
    (OUT / "404.html").write_text(missing.replace('href="../"', 'href="/"'))


def main():
    # Build beside the live site and swap at the end, so two builds at once cannot break each other.
    OUT.mkdir(parents=True)
    build_dir(ROOT)
    write_root_llms()
    write_site_files()
    old = OUT.with_name(OUT.name + "-old")
    if SITE.exists():
        SITE.rename(old)
    OUT.rename(SITE)
    shutil.rmtree(old, ignore_errors=True)
    print("built %d pages in %s" % (sum(1 for _ in SITE.rglob("*.html")), SITE))


if __name__ == "__main__":
    main()
