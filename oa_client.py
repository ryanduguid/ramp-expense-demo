"""OpenAccountants MCP client.

Talks to the OpenAccountants MCP server over JSON-RPC 2.0 at
https://www.openaccountants.com/api/mcp. The MCP requires authentication on tool
calls, so a token (OA_MCP_TOKEN) is needed for live mode. Without one, this
client returns bundled sample responses that mirror the live shape so the demo
runs end to end.

  - start(intent, jurisdiction)  -> which skill governs the question
  - get_skill(slug)              -> deductibility rules, tier, and per-skill approval metadata
                                    (status: "approved" | "not_yet_approved", label,
                                    and accountant object when approved)
"""

from __future__ import annotations

import json
import os
import urllib.request
import urllib.error

MCP_URL = os.environ.get("OA_MCP_URL", "https://www.openaccountants.com/api/mcp")
MCP_TOKEN = os.environ.get("OA_MCP_TOKEN")


class OAClient:
    def __init__(self, token: str | None = MCP_TOKEN, url: str = MCP_URL):
        self.token = token
        self.url = url
        self._id = 0

    @property
    def live(self) -> bool:
        return bool(self.token)

    def start(self, intent: str, jurisdiction: str) -> dict:
        if not self.live:
            return _MOCK_START.get(jurisdiction.upper(), _MOCK_START["_DEFAULT"])
        return self._call("start", {"intent": intent, "jurisdiction": jurisdiction})

    def get_skill(self, slug: str) -> dict:
        if not self.live:
            return _MOCK_SKILL.get(slug, _MOCK_SKILL["_DEFAULT"])
        return self._call("get_skill", {"slug": slug})

    def _call(self, tool: str, arguments: dict) -> dict:
        self._id += 1
        body = json.dumps(
            {"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
             "params": {"name": tool, "arguments": arguments}}
        ).encode()
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"  # scheme TBD; swap if OA uses apikey
        req = urllib.request.Request(self.url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                payload = json.load(resp)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"OA MCP HTTP {e.code}: {e.read().decode()[:300]}") from e
        if "error" in payload and payload["error"]:
            raise RuntimeError(f"OA MCP error: {payload['error']}")
        result = payload.get("result", {})
        if isinstance(result.get("structuredContent"), (dict, list)):
            return result["structuredContent"]
        text = (result.get("content") or [{}])[0].get("text", "{}")
        return json.loads(text)


def format_trust(meta: dict, *, live: bool) -> str:
    """Format skill attribution, keeping sample fixtures separate from live approval."""
    if not live:
        return "bundled sample fixture, not accountant sign-off"
    tier = meta.get("tier")
    prefix = f"tier {tier}, " if tier is not None else ""
    approval = meta.get("approval")
    if isinstance(approval, dict) and approval.get("status") == "approved":
        accountant = approval.get("accountant")
        name = accountant.get("name") if isinstance(accountant, dict) else None
        name = name.strip() if isinstance(name, str) else ""
        if name:
            return f"{prefix}approved by {name}"
    return f"{prefix}live skill, not yet accountant-approved"


# --- Bundled sample responses (mirror live MCP shape) ----------------------
# Illustrative fixtures only — mock responses carry no accountant sign-off.
# Live, every field (including per-skill approval metadata) comes from get_skill.

_SAMPLE_APPROVAL = {
    "status": "sample_fixture",
    "label": "bundled sample fixture, not live accountant sign-off",
    "accountant": None,
}

_MOCK_START = {
    "GB": {"jurisdiction": "GB", "skills_to_load": ["gb-expense-deductibility"],
           "next_action": "Load the skill, then classify each expense."},
    "US": {"jurisdiction": "US", "skills_to_load": ["us-expense-deductibility"],
           "next_action": "Load the skill, then classify each expense."},
    "_DEFAULT": {"jurisdiction": "EU", "skills_to_load": ["expense-deductibility"],
                 "next_action": "Load the skill, then classify each expense."},
}

# Per tax-category rules: deductible (yes|partial|conditional|no), the VAT/input-tax
# recoverability, and a one-line basis. Illustrative — production reads the full
# skill markdown / an agent reasons over it.
_MOCK_SKILL = {
    "gb-expense-deductibility": {
        "slug": "gb-expense-deductibility",
        "name": "United Kingdom — expense deductibility & VAT recovery",
        "jurisdiction": "GB", "tier": 1, "verifier": None,
        "approval": dict(_SAMPLE_APPROVAL),
        "rules": {
            "client_entertainment": {"deductible": "no", "vat_recoverable": False,
                "basis": "Client/business entertaining is not deductible for UK corporation tax (CTA 2009 s1298) and input VAT is blocked."},
            "staff_entertainment": {"deductible": "conditional", "vat_recoverable": True,
                "basis": "Annual staff event deductible up to £150/head; input VAT recoverable."},
            "software": {"deductible": "yes", "vat_recoverable": True, "basis": "Wholly-and-exclusively business cost; input VAT recoverable on a valid VAT invoice."},
            "office_supplies": {"deductible": "yes", "vat_recoverable": True, "basis": "Allowable business expense; input VAT recoverable."},
            "travel": {"deductible": "yes", "vat_recoverable": True, "basis": "Business travel allowable; input VAT recoverable."},
        },
        "source": "https://www.openaccountants.com/skills/gb-expense-deductibility",
    },
    "us-expense-deductibility": {
        "slug": "us-expense-deductibility",
        "name": "United States — business expense deductibility",
        "jurisdiction": "US", "tier": 1, "verifier": None,
        "approval": dict(_SAMPLE_APPROVAL),
        "rules": {
            "client_meals": {"deductible": "partial", "deductible_pct": 0.5, "vat_recoverable": None,
                "basis": "Business meals 50% deductible (IRC §274(n)); keep business-purpose documentation."},
            "entertainment": {"deductible": "no", "vat_recoverable": None,
                "basis": "Entertainment is non-deductible post-TCJA (IRC §274(a))."},
            "software": {"deductible": "yes", "vat_recoverable": None, "basis": "Ordinary & necessary business expense (IRC §162)."},
            "office_supplies": {"deductible": "yes", "vat_recoverable": None, "basis": "Ordinary & necessary business expense (IRC §162)."},
            "travel": {"deductible": "yes", "vat_recoverable": None, "basis": "Business travel deductible (IRC §162(a)(2))."},
        },
        "source": "https://www.openaccountants.com/skills/us-expense-deductibility",
    },
    "_DEFAULT": {
        "slug": "expense-deductibility", "name": "Expense deductibility",
        "jurisdiction": "EU", "tier": 2, "verifier": None,
        "approval": dict(_SAMPLE_APPROVAL), "rules": {},
        "source": "https://www.openaccountants.com/skills",
    },
}
