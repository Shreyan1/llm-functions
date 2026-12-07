# deferred-tools

`deferred-tools` sends the model a one-line index of an agent's many tools and full definitions of only the tools it has asked to load.

Known as: tool search (Claude API, Claude Code, GitHub Copilot CLI, OpenAI API), deferred tool loading, `defer_loading`.

## What it does

Every request carries the full definition of every tool the model may call. With fifty tools that is thousands of tokens on every turn, mostly for tools the task never touches.

`deferred-tools` keeps a few tools you name fully loaded and lists the rest as ==one line each== inside one extra tool, `load_tools`. The model calls it with exact names or a few search words. The function returns the tools list for the next request, with those definitions added at the end, and a short text to send back as the tool result. For example, with forty tools and three kept:

```
first request   read_file, edit_file, run_shell, load_tools (37 one-line entries)     3,100 tokens
model calls     load_tools {"names": ["get_weather"]}
next request    the same four, then get_weather                                        3,250 tokens
```

The token counts are an example. No model is called and the input is not changed.

## The problem

A tools list grows quietly, because each server or plugin adds its own tools and the agent pays for all of them on every turn.

- **The context window fills before work starts:** On a 16,000-token local model, forty tools at 200 tokens each would take half the window before the first message.
- **The model picks worse:** Anthropic's docs say Claude's choice of tool degrades past 30 to 50 tools.
- **Trimming by hand breaks tasks:** Leaving tools out saves tokens, but the model then cannot do the tasks that needed them.

Deferring keeps every tool reachable while sending few definitions.

## Flowchart

The whole function at a glance. Caller mistakes raise an error, and model mistakes come back as text for the model.

```flowchart
start: DEFERRED_TOOLS(tools, loaded, arguments, keep)
step: Index the tools, one line for each tool not kept
if: Duplicate or unknown names? | yes: end: Error
if: Did the model call load_tools? | no: end: Return kept + load_tools + loaded
if: Arguments unusable? | yes: end: Same list, and the expected format
step: Match names, ignoring case, and search for the rest
step: Load the new ones, up to max_loaded
step: Write a line for loaded, already there, over and not found
end: Return kept + load_tools + loaded, and that text
```

## Algorithm

The same path in words. Step 1 checks the inputs, steps 2 to 5 handle the call, and step 6 builds the list.

1. **Index:** Kept tools go into the list as they are. Every other tool becomes one line, its name and the first line of its description. A duplicate name, or an unknown one in `keep` or `loaded`, is an error, because it is the caller's mistake. {lines 1-7}
2. **Read the call:** Parse the arguments, reading an empty string as `{}`. Names may be a list or one string, split at commas. With nothing usable, the tool result shows the expected format and nothing changes. {lines 8-12}
3. **Find:** Match the names against the tools, ignoring case. Names that match nothing join the query as search words, because a model may write "weather" where it meant `get_weather`. {lines 14-15}
4. **Load within the cap:** Each tool found is loaded already, new, or over the `max_loaded` limit. Loaded tools stay where they are. {lines 16-19}
5. **Report:** Write one line for each outcome, so the model knows what it can call now and why anything is missing. {lines 20-21}
6. **Build the list:** Return the kept tools, then `load_tools`, then the loaded tools in the order they were loaded. {lines 22-23}

## Pseudocode

The exact version. The rest of the page refers to these line numbers.

```pseudocode
DEFERRED_TOOLS(tools, loaded, arguments, keep, max_loaded, max_results)
 1  if max_loaded < 1 or max_results < 1 then error
 2  for each t in tools do
 3      if t has no name, or its name is taken or is "load_tools" then error
 4      if t.name ∈ keep then kept ← kept + [t]
 5      else index ← index + ["- " + t.name + ": " + first line of t.description]
 6  if keep names an unknown tool, or loaded names one not deferred, then error
 7  loaded ← loaded without repeats; content ← ""
 8  if arguments ≠ none then
 9      args ← JSON(arguments), reading "" as {}
10      asked ← SPLIT(args.names, or args.name if there is no names)
11      if args is not an object or asked and args.query are both empty then
12          content ← HOW                             ▷ shows the expected format
13      else
14          wanted ← asked names of tools, ignoring case; missing ← the rest
15          hits ← SEARCH(args.query + " " + missing, tools, max_results)
16          for each n in wanted + hits, without repeats do
17              if n ∈ loaded or n ∈ keep then already ← already + [n]
18              else if |loaded| + |new| ≥ max_loaded then over ← over + [n]
19              else new ← new + [n]
20          content ← one line each for new, already, over, missing, no hits
21          loaded ← loaded + new
22  meta ← [LOAD_TOOLS_DEFINITION(index)] if index is not empty, else []
23  return (kept + meta + [the tool named n, for each n in loaded], loaded, content)
```

```pseudocode
SEARCH(text, tools, max_results)
1  words ← SPLIT(lower(text)), without stop words and words under 3 characters
2  for each t in tools do
3      s ← 0
4      for each w in words do
5          if w is in t.name then s ← s + 2
6          else if w is in t.description or an argument name then s ← s + 1
7      if s > 0 then scored ← scored + [(s, t.name)]
8  return the first max_results names of scored, highest s first, ties in tool order
```

`SPLIT` cuts at commas and spaces and trims punctuation from each end of every word, so `"read_file(), send_email"` gives two names.

## Key decisions

Each of these could have gone another way. This is the choice made here, and why.

- **Where does the index go?** In the description of `load_tools`, so the tools list carries everything and the system prompt never changes.
- **Names, search, or both?** ==Both, in one tool.== Exact names are certain once the model has read the index. Search covers a model that remembers what a tool does but not its name.
- **What kind of search?** Plain word matching, where a word in the name counts twice. It needs no index and gives the same order in all three languages. Embeddings or BM25 may rank better on very large catalogues.
- **What happens at the cap?** New tools are refused with a line that says so. Removing the oldest instead could make the model load and unload the same tools in turn.
- **How long do tools stay loaded?** Until the caller passes a shorter `loaded`, for example an empty one after `compact`. Loaded tools join only at the end, so the start of each request stays the same for a prompt cache.
- **Which tools to keep?** The caller decides. Keep the three to five used on most turns, so the model need not load them first.
- **Why not raise on bad arguments?** They are the model's mistake, and an error would stop the turn. A tool result lets the model try again.

## Use it

Make the first list once, send `state["tools"]` with every request, and route `load_tools` calls here instead of to your tool runner.

```python
from deferred_tools import deferred_tools

KEEP = ["read_file", "edit_file", "run_shell"]       # the tools used on most turns
state = deferred_tools(ALL_TOOLS, keep=KEEP)         # each request: llm(messages, state["tools"])

def run_call(call):                                  # call = one entry of message["tool_calls"]
    global state
    fn = call["function"]
    if fn["name"] != "load_tools":
        return run_tool(fn["name"], fn["arguments"])
    state = deferred_tools(ALL_TOOLS, state["loaded"], fn["arguments"], keep=KEEP)
    return state["content"]                          # becomes the tool result the model reads
```

## Code

The same function in three languages. Each file is complete on its own and gives the same list and the same text for the same call.

{{code}}

## On local models

Small models slip more often with a tool that loads other tools. These are the slips this function handles.

- **`name` instead of `names`:** Accepted as if it were `names`.
- **Several names in one string** (`"run_shell, send_email()"`): Split at commas and spaces, with brackets and quotes trimmed.
- **The wrong case** (`Edit_File`): Names are matched ignoring case, and the real name is loaded.
- **A description where a name should be** (`"weather"`): Searched for as words, so `get_weather` still loads.
- **Arguments that are not a JSON object:** The tool result shows the expected format and the list stays as it was.
- **Calling a tool before loading it:** That call goes to your tool runner, not here. Answer it with a tool result saying to call `load_tools` first.

## How it was tested

{{verified}}

## In real tools

Four tools that solve the same problem, and what each is documented as doing. Nothing here is copied from them.

- **Claude API:** Documented as searching names, descriptions and argument names by regex or BM25 and returning up to five tools per search by default, while the caller still sends every definition. [Tool search tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool)
- **Claude Code:** Documented as loading only tool names at session start, and keeping loaded tools until compaction. `ENABLE_TOOL_SEARCH` sets when deferral starts. [MCP tool search](https://code.claude.com/docs/en/mcp), [Agent SDK tool search](https://code.claude.com/docs/en/agent-sdk/tool-search)
- **GitHub Copilot CLI:** Documented as skipping tool search below about 30 tools and keeping loaded tools for the rest of the conversation. [Tool search](https://docs.github.com/en/copilot/concepts/agents/copilot-cli/tool-search)
- **OpenAI API:** Documented as adding loaded tools at the end of the context to keep the cache, and as letting the search run in your own code. [Tool search](https://developers.openai.com/api/docs/guides/tools-tool-search)
