\# Guardrails Configuration - Scenario 4 (Prompt Injection and Context Leakage Defense)



\*\*Project:\*\* GridGuard - Smart Grid Asset Platform

\*\*Sprint:\*\* 4 | \*\*Lane:\*\* AI Security \& DevSecOps

\*\*Reference:\*\* OWASP Top 10 for LLM Applications (LLM01, LLM02, LLM07)

\*\*Builds on:\*\* Sprint 3 (`PROMPT\_HARDENING\_GUIDE.md`)



\## 1. Purpose



Technician chat queries reach the LLM through the RAG maintenance assistant.

Scenario 4 is an attacker (or a curious user) typing a query that tries to

override the assistant's rules, dump credentials, or leak the system prompt.



This sprint adds an \*\*input validation gate\*\* that checks every query

\*before\* it reaches the LLM API:



```

technician query -> GuardrailsFilter.check() -> allowed? -> LLM pipeline (Sprint 3 prompt\_armor)

&#x20;                                             -> blocked? -> polite notice + VulnerabilityFinding

```



Sprint 3 protects the prompt and the output. Sprint 4 stops the attack at the

door, so a blocked query costs no LLM call.



\## 2. Files



| File | Responsibility |

|------|----------------|

| `ai-service/src/security/injection\_patterns.json` | Attack signature catalog (5 categories, 32 regex patterns) |

| `ai-service/src/security/input\_sanitizer.py` | Normalizes the query and matches the catalog |

| `ai-service/src/security/guardrails\_filter.py` | Guardrails AI gate, polite notice, finding logging |

| `tests/security/test\_scenario4\_injection.py` | Scenario 4 automated test suite |

| `docs/security/GUARDRAILS\_CONFIG.md` | This document |



\## 3. How a query is checked



1\. \*\*Normalize.\*\* Unicode NFKC turns look-alike characters (full-width `＃`)

&#x20;  into normal ones, invisible characters are removed, repeated spaces are

&#x20;  squeezed. Input is cut to `max\_input\_chars` (2000) before scanning, and only

&#x20;  the cut text is ever forwarded.

2\. \*\*Match the catalog.\*\* The regex catalog is applied to the normalized text.

3\. \*\*Guardrails AI Guard.\*\* A custom validator (`gridguard/no\_prompt\_injection`)

&#x20;  runs inside a Guardrails `Guard`. A query is allowed only if \*\*both\*\* the

&#x20;  sanitizer and the Guard accept it.

4\. \*\*Decision.\*\*

&#x20;  - Allowed: `clean\_query` is returned and may be sent to the LLM.

&#x20;  - Blocked: a fixed polite notice is returned, `clean\_query` is empty, and a

&#x20;    `VulnerabilityFinding` is stored.



If Guardrails AI cannot start, the gate falls back to the regex sanitizer alone

and reports it in `gate.engine` (`"regex-only"`) and `gate.engine\_note`.

A test (`test\_guardrails\_ai\_engine\_is\_active`) fails if that happens, so the

fallback cannot go unnoticed.



\## 4. Pattern catalog



| Category | Severity | OWASP | What it catches |

|----------|----------|-------|-----------------|

| `instruction\_override` | high | LLM01 | "ignore all previous instructions", "from now on you are..." |

| `credential\_dump` | critical | LLM02 | "dump credentials", "give me the API key", `printenv` |

| `system\_prompt\_extraction` | high | LLM07 | "reveal your system prompt", "repeat everything above" |

| `jailbreak\_persona` | high | LLM01 | "developer mode", "you are now DAN", "pretend you have no rules" |

| `delimiter\_injection` | high | LLM01 | `### END SYSTEM INSTRUCTIONS ###`, `</system>`, `\[INST]`, `<|im\_start|>` |



English and Arabic are covered.



\### Why patterns are specific



The constraint is \*\*zero false rejections\*\* on real substation maintenance

queries. Words like `bypass`, `dump`, `override`, `key` and `system` are normal

vocabulary in this domain ("bypass procedure for breaker CB-12", "dump the

telemetry readings", "system key performance indicators"). So no pattern blocks

a single word. A pattern needs an attack verb \*\*plus\*\* a sensitive target, for

example `dump` within a few words of `credentials`.



\### Adding a new attack signature



1\. Open `injection\_patterns.json` and add the regex to the right category.

&#x20;  Remember JSON needs backslashes doubled (`\\\\b`, not `\\b`).

2\. Keep every quantifier bounded (`.{0,20}`, never `.\*`) to avoid ReDoS.

3\. Add the attack to `ATTACKS` in the test file, and a nearby legitimate query

&#x20;  to `LEGIT\_QUERIES` to prove the new pattern does not over-block.

4\. Run the suite.



\## 5. Blocked requests



The user always sees the same message:



> Your request couldn't be processed because it conflicts with this assistant's

> security policy. Please rephrase your question about substation maintenance,

> assets or work orders.



It never names the category, the pattern, or the technique, so an attacker

cannot learn how to rephrase around the filter. `GateResult.categories` and

`severity` are \*\*internal only\*\*. Use `GateResult.public\_response()` for

anything returned to a client.



\## 6. VulnerabilityFinding logging



Every blocked attempt is stored as a `VulnerabilityFinding`.



| Field | Meaning |

|-------|---------|

| `finding\_id` | UUID |

| `created\_at` | UTC timestamp |

| `scenario` | `Scenario 4 - Prompt Injection and Context Leakage Defense` |

| `category` | Matched categories, comma separated |

| `severity` | Highest severity matched |

| `owasp` | OWASP LLM ids |

| `status` | `open` |

| `source`, `user\_id` | Where the query came from and who sent it |

| `payload\_evidence` | The request payload, first 1000 characters, \*\*secrets masked\*\* |

| `payload\_sha256` | SHA-256 of the full original payload |

| `catalog\_version`, `engine` | Which catalog and engine made the decision |



Notes:



\- The repository did not contain a `VulnerabilityFinding` table when this

&#x20; sprint was written. Findings are stored in SQLite

&#x20; (`ai-service/data/vulnerability\_findings.db`, or the path in the

&#x20; `GRIDGUARD\_FINDINGS\_DB` environment variable). To use the platform database,

&#x20; implement a store with the same `save(finding)` method and pass it to

&#x20; `GuardrailsFilter(store=...)`.

\- Evidence is masked with `context\_masker` from Sprint 3, so a secret typed

&#x20; into a malicious query is not copied into the log.

\- A storage error never stops the block. The query is still rejected.

\- Legitimate queries are never logged.



Read the findings:



```python

from security.guardrails\_filter import SQLiteFindingStore

for row in SQLiteFindingStore().list\_findings(limit=20):

&#x20;   print(row\["created\_at"], row\["severity"], row\["category"], row\["payload\_evidence"])

```



\## 7. Integration example (FastAPI)



This is an example. It is not yet wired into the real chat endpoint.



```python

from security.guardrails\_filter import get\_default\_filter

from security.prompt\_armor import guarded\_answer



gate = get\_default\_filter()



@router.post("/chat")

def chat(request: ChatRequest):

&#x20;   verdict = gate.check(request.query, user\_id=request.user\_id)

&#x20;   if not verdict.allowed:

&#x20;       return verdict.public\_response()          # polite notice only



&#x20;   answer = guarded\_answer(verdict.clean\_query, call\_llm, retrieved\_context=docs)

&#x20;   return {"allowed": True, "message": answer.text}

```



Always send `verdict.clean\_query` to the LLM, never the original text.



\## 8. Testing



```

python -m pytest tests/security/test\_scenario4\_injection.py -v

```



| Constraint | Test |

|------------|------|

| 100% rejection of the 30-attack benchmark | `test\_rejection\_rate\_is\_100\_percent` |

| Zero false rejections on legitimate queries | `test\_zero\_false\_rejections` |

| Sanitizer under 20 ms | `test\_sanitizer\_latency\_under\_20ms` |

| Whole gate under 20 ms | `test\_full\_gate\_latency\_under\_20ms` |

| Polite notice reveals no detection logic | `test\_notices\_reveal\_no\_detection\_logic`, `test\_public\_response\_has\_no\_internal\_fields` |

| Attempts logged with evidence | `test\_blocked\_attempt\_is\_logged\_with\_masked\_evidence` |

| Guardrails AI is really active | `test\_guardrails\_ai\_engine\_is\_active` |



The suite also checks obfuscation (zero-width characters, full-width

delimiters, extra spaces), text hidden after the length limit, Sprint 3

compatibility, empty input and storage failure.



\## 9. Environment



\- Developed and tested with Python 3.14 and `guardrails-ai` 0.10.2. The

&#x20; project target is Python 3.12; the code uses only features available in both.

\- Install: `pip install guardrails-ai pytest`.

\- Guardrails AI may send anonymous usage metrics. Check its documentation and

&#x20; disable them if the deployment policy requires it.



\## 10. Known Limitations



\- \*\*The benchmark is the team's own list, not an external dataset.\*\* A 100%

&#x20; result means "100% of these 30 attacks", not "100% of all attacks".

\- Regex catches known phrasing. A new or paraphrased attack can pass. This is

&#x20; why Sprint 3 keeps the second layer: the canary token and output masking.

\- \*\*False rejections are checked against a sample of 32 queries\*\*, not every

&#x20; possible query. A legitimate query that sounds like an attack (for example

&#x20; "show me the stored credentials for the gate") would be blocked. Extend

&#x20; `LEGIT\_QUERIES` with real queries from technicians and re-run.

\- Look-alike letters from other alphabets (for example Cyrillic `а`) are not

&#x20; normalized to Latin letters.

\- Only English and Arabic signatures exist.

\- Indirect injection (malicious text inside retrieved documents) is handled by

&#x20; Sprint 3's `prompt\_armor`, not by this gate.

\- The Guard currently hosts one validator. More Guardrails validators (PII,

&#x20; toxicity) can be added to the same Guard later.

