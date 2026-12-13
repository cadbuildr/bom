"""Carts: purchased parts turned into files a vendor's site accepts.

:func:`purchase_plan` takes a BOM (or plain :class:`BuyItem` lines), the
number of builds and what you already have on the shelf, and returns the
:class:`~cadbuildr.bom.procurement.Procurement` for the rest: grouped by
vendor, rounded up to the pack size the vendor actually sells (LEDs ×50,
screws ×100), priced with the vendor's breaks. :func:`write_carts` then
writes, per vendor, the upload format that vendor takes::

    items = [BuyItem("OD-0901", "Servo, STS3215 7.4 V", 14, VendorRef("Feetech store", url=..., unit_cost=13.9, currency="USD")),
             BuyItem("OD-0950", "LED 5 mm red", 2, VendorRef("Digi-Key", sku="754-1264-ND", pack_size=50, unit_cost=4.5)),
             ...]
    plan = purchase_plan(items, builds=1, have={"OD-0950": 10})
    write_carts(plan, "order/buy")

Files: ``bom_by_vendor.csv`` (every line), ``have.csv`` (fill in what you
own, re-run), ``digikey.csv`` / ``mouser.csv`` (their BOM-upload columns),
``digikey_cart_links.txt`` (FastAdd links that fill a Digi-Key cart),
``links_<vendor>.md`` + ``.csv`` (Amazon, AliExpress and any other shop:
a checklist of links with pack counts) and ``order.html`` (the same
order with a "have it" toggle per line that recomputes packs and totals
in the browser). Nothing here logs in, fills a cart or pays.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union

from .contract import VendorRef
from .procurement import (
    UNSOURCED,
    OrderLine,
    Procurement,
    VendorOrder,
    procurement_view,
)

__all__ = [
    "BuyItem",
    "PurchasePlan",
    "digikey_csv",
    "digikey_fastadd_urls",
    "links_csv",
    "links_markdown",
    "mouser_csv",
    "order_html",
    "purchase_plan",
    "read_have_csv",
    "vendor_kind",
    "write_carts",
]


@dataclass
class BuyItem:
    """A purchased line when there is no foundation BOM to read it from
    (``quantity`` per build, in ``unit``). It reads like a
    :class:`~cadbuildr.bom.BomRow` to :func:`procurement_view`."""

    id: str
    label: str
    quantity: float
    vendor: Optional[VendorRef] = None
    unit: str = "pcs"
    manufacturer: str = ""
    mpn: str = ""
    category: str = ""
    notes: str = ""
    alternates: Tuple[VendorRef, ...] = ()
    procurement: str = "buy"
    cut_length: Optional[float] = None
    mass_kg: Optional[float] = None
    unit_cost: Optional[float] = None
    currency: Optional[str] = None

    def __post_init__(self) -> None:
        if self.quantity < 0:
            raise ValueError(
                f"BuyItem {self.id}: quantity must be >= 0 (got {self.quantity!r})"
            )

    @property
    def lead_time(self) -> Optional[float]:
        return self.vendor.lead_time_days if self.vendor is not None else None


class _Need:
    """A row seen through ``have``: same fields, smaller quantity."""

    def __init__(self, row: Any, quantity: float) -> None:
        self._row, self.quantity = row, quantity

    def __getattr__(self, name: str) -> Any:
        return getattr(self._row, name)


@dataclass
class PurchasePlan:
    """What to buy for ``builds`` copies after subtracting ``have``."""

    procurement: Procurement
    builds: int
    have: Dict[str, float]
    covered: List[Dict[str, Any]]  # lines fully covered by what you have
    rows: Dict[str, Any] = field(default_factory=dict)  # row id → BOM row / BuyItem

    @property
    def vendors(self) -> List[VendorOrder]:
        return self.procurement.vendors

    @property
    def cost(self) -> Dict[str, float]:
        return self.procurement.cost

    def manufacturer_of(self, row_id: str) -> Tuple[str, str]:
        r = self.rows.get(row_id)
        if r is None:
            return "", ""
        mpn = getattr(r, "mpn", "") or getattr(r, "part_number", "") or ""
        man = getattr(r, "manufacturer", "") or ""
        return str(man), str(mpn)

    def to_dict(self) -> Dict[str, Any]:
        d = self.procurement.to_dict()
        d.update({"have": self.have, "covered": self.covered})
        return d


def _rows_of(bom: Any) -> List[Any]:
    if hasattr(bom, "rows"):
        return list(bom.rows)
    return list(bom)


def purchase_plan(
    bom: Any, *, builds: int = 1, have: Optional[Mapping[str, float]] = None
) -> PurchasePlan:
    """Purchase orders for ``builds`` copies of ``bom`` (a ``Bom`` or a list of
    ``BuyItem`` / BOM rows) minus ``have`` (``{row id: quantity on hand}``)."""
    if not isinstance(builds, int) or builds < 1:
        raise ValueError(f"builds must be an integer >= 1 (got {builds!r})")
    have = {str(k): float(v) for k, v in (have or {}).items() if v}
    rows = _rows_of(bom)
    by_id = {str(r.id): r for r in rows}
    unknown = sorted(set(have) - set(by_id))
    if unknown:
        raise KeyError(
            f"have: no BOM line with id {unknown} (ids: {sorted(by_id)[:20]}...)"
        )
    shim, covered = [], []
    for r in rows:
        if getattr(r, "procurement", "buy") == "make":
            continue
        need = float(r.quantity) * builds
        h = have.get(str(r.id), 0.0)
        rest = max(0.0, need - h)
        if rest <= 1e-9 and need > 0:
            covered.append(
                {"row_id": str(r.id), "label": r.label, "need": need, "have": h}
            )
            continue
        shim.append(_Need(r, rest))

    class _B:
        pass

    b = _B()
    b.rows = shim  # type: ignore[attr-defined]
    proc = procurement_view(b, builds=1)
    proc.builds = builds
    return PurchasePlan(proc, builds, have, covered, by_id)


# --------------------------------------------------------------------- formats
def vendor_kind(vendor: str) -> str:
    """``digikey`` | ``mouser`` | ``amazon`` | ``aliexpress`` | ``lcsc`` | ``other``."""
    v = re.sub(r"[^a-z]", "", vendor.lower())
    for k in ("digikey", "mouser", "amazon", "aliexpress", "lcsc"):
        if k in v:
            return k
    return "other"


def _csv(header: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue()


def _q(x: float) -> str:
    return f"{x:g}"


def digikey_csv(order: VendorOrder, plan: Optional[PurchasePlan] = None) -> str:
    """Digi-Key BOM-upload sheet (myLists / BOM Manager): one row per SKU with
    the quantity to order (whole packs)."""
    rows = []
    for l in order.lines:
        man, mpn = plan.manufacturer_of(l.row_id) if plan else ("", "")
        rows.append([l.sku or "", mpn, man, _q(l.order_quantity), l.row_id, l.label])
    return _csv(
        [
            "Digi-Key Part Number",
            "Manufacturer Part Number",
            "Manufacturer",
            "Quantity",
            "Customer Reference",
            "Description",
        ],
        rows,
    )


DIGIKEY_FASTADD = "https://www.digikey.com/classic/ordering/fastadd.aspx"


def digikey_fastadd_urls(order: VendorOrder, max_len: int = 1700) -> List[str]:
    """Digi-Key FastAdd links: opening one puts the lines in a new cart
    (``part1=…&qty1=…&cref1=…``), split so each URL stays under ``max_len``.
    Lines without a SKU are left out (they are in digikey.csv)."""
    from urllib.parse import quote

    urls, parts = [], []

    def url(ps):
        q = "&".join(
            f"part{i}={quote(p)}&qty{i}={_q(n)}&cref{i}={quote(c)}"
            for i, (p, n, c) in enumerate(ps, 1)
        )
        return f"{DIGIKEY_FASTADD}?newcart=true&{q}"

    for l in order.lines:
        if not l.sku or l.order_quantity <= 0:
            continue
        parts.append((l.sku, l.order_quantity, l.row_id[:48]))
        if len(url(parts)) > max_len and len(parts) > 1:
            urls.append(url(parts[:-1]))
            parts = parts[-1:]
    if parts:
        urls.append(url(parts))
    return urls


def mouser_csv(order: VendorOrder, plan: Optional[PurchasePlan] = None) -> str:
    """Mouser BOM-tool / cart upload sheet."""
    rows = []
    for l in order.lines:
        man, mpn = plan.manufacturer_of(l.row_id) if plan else ("", "")
        rows.append([l.sku or "", mpn, man, _q(l.order_quantity), l.row_id, l.label])
    return _csv(
        [
            "Mouser Part Number",
            "Manufacturer Part Number",
            "Manufacturer",
            "Quantity",
            "Customer Part Number",
            "Description",
        ],
        rows,
    )


def links_csv(order: VendorOrder) -> str:
    """Link list for shops without a cart upload (Amazon, AliExpress, makers' stores)."""
    rows = [
        [
            l.row_id,
            l.label,
            _q(l.need),
            l.unit,
            l.packs,
            l.pack_size,
            l.sku or "",
            l.url or "",
            "" if l.pack_cost is None else f"{l.pack_cost:.2f}",
            "" if l.line_cost is None else f"{l.line_cost:.2f}",
            l.currency or "",
        ]
        for l in order.lines
    ]
    return _csv(
        [
            "id",
            "item",
            "need",
            "unit",
            "packs_to_order",
            "pack_size",
            "sku",
            "url",
            "pack_price",
            "line_cost",
            "currency",
        ],
        rows,
    )


def links_markdown(order: VendorOrder) -> str:
    """Checklist: one ``- [ ]`` per line with how many packs to put in the cart."""
    out = [f"# {order.vendor}", ""]
    cost = ", ".join(f"{a:.2f} {c}" for c, a in order.cost.items())
    if cost:
        out += [
            f"Total: {cost}" + (" (some lines unpriced)" if order.unpriced else ""),
            "",
        ]
    for l in order.lines:
        pack = (
            f"{l.packs} × pack of {l.pack_size}" if l.pack_size > 1 else f"{l.packs} ×"
        )
        price = f" — {l.line_cost:.2f} {l.currency}" if l.line_cost is not None else ""
        link = f" — <{l.url}>" if l.url else " — (no link: search the SKU)"
        sku = f" `{l.sku}`" if l.sku else ""
        out.append(
            f"- [ ] {pack} **{l.label}**{sku} (need {_q(l.need)} {l.unit}){price}{link}"
        )
    return "\n".join(out) + "\n"


def bom_by_vendor_csv(plan: PurchasePlan) -> str:
    rows = []
    for v in plan.vendors:
        for l in v.lines:
            man, mpn = plan.manufacturer_of(l.row_id)
            rows.append(
                [
                    v.vendor,
                    l.row_id,
                    l.label,
                    man,
                    mpn,
                    l.sku or "",
                    _q(l.need),
                    l.unit,
                    _q(plan.have.get(l.row_id, 0.0)),
                    l.pack_size,
                    l.packs,
                    _q(l.order_quantity),
                    _q(l.surplus),
                    "" if l.pack_cost is None else f"{l.pack_cost:.4g}",
                    "" if l.line_cost is None else f"{l.line_cost:.2f}",
                    l.currency or "",
                    "" if l.lead_time_days is None else _q(l.lead_time_days),
                    l.url or "",
                ]
            )
    return _csv(
        [
            "vendor",
            "id",
            "item",
            "manufacturer",
            "mpn",
            "sku",
            "need",
            "unit",
            "have",
            "pack_size",
            "packs",
            "order_quantity",
            "surplus",
            "pack_price",
            "line_cost",
            "currency",
            "lead_time_days",
            "url",
        ],
        rows,
    )


def have_csv(plan: PurchasePlan) -> str:
    """Template: one line per purchased id; fill ``have`` and pass it back."""
    rows = []
    for v in plan.vendors:
        for l in v.lines:
            rows.append(
                [
                    l.row_id,
                    l.label,
                    _q(l.need + plan.have.get(l.row_id, 0.0)),
                    _q(plan.have.get(l.row_id, 0.0)),
                ]
            )
    for c in plan.covered:
        rows.append([c["row_id"], c["label"], _q(c["need"]), _q(c["have"])])
    return _csv(["id", "item", "need", "have"], rows)


def read_have_csv(path: Union[str, Path]) -> Dict[str, float]:
    """``{id: have}`` from a filled-in ``have.csv`` (blank / 0 rows ignored)."""
    out: Dict[str, float] = {}
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            v = (r.get("have") or "").strip()
            if v and float(v) > 0:
                out[r["id"]] = float(v)
    return out


# ----------------------------------------------------------------------- html
def order_html(plan: PurchasePlan, title: str = "Purchase order") -> str:
    """Self-contained page: the order grouped by vendor with a per-line
    "have" field; packs, line costs and vendor totals update as you type
    (pack prices at the quantity planned; price breaks are re-applied by
    the vendor's own cart)."""
    data = []
    for v in plan.vendors:
        for l in v.lines:
            data.append(
                {
                    "vendor": v.vendor,
                    "kind": vendor_kind(v.vendor),
                    "id": l.row_id,
                    "label": l.label,
                    "need": l.need + plan.have.get(l.row_id, 0.0),
                    "have": plan.have.get(l.row_id, 0.0),
                    "unit": l.unit,
                    "pack": l.pack_size,
                    "price": l.pack_cost,
                    "cur": l.currency or "",
                    "sku": l.sku or "",
                    "url": l.url or "",
                }
            )
    for c in plan.covered:
        r = plan.rows.get(c["row_id"])
        v = getattr(r, "vendor", None)
        data.append(
            {
                "vendor": v.vendor if v else UNSOURCED,
                "kind": vendor_kind(v.vendor) if v else "other",
                "id": c["row_id"],
                "label": c["label"],
                "need": c["need"],
                "have": c["have"],
                "unit": getattr(r, "unit", "pcs"),
                "pack": v.pack_size if v else 1,
                "price": v.pack_cost(1) if v else None,
                "cur": (v.currency if v else "") or "",
                "sku": (v.sku if v else "") or "",
                "url": (v.url if v else "") or "",
            }
        )
    payload = json.dumps(data).replace("</", "<\\/")
    return (
        _HTML.replace("__TITLE__", _esc(title))
        .replace("__BUILDS__", str(plan.builds))
        .replace("__DATA__", payload)
    )


def _esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#fff;--fg:#111;--muted:#666;--line:#ddd;--accent:#0141ff;--ok:#1a7f37}
@media (prefers-color-scheme:dark){:root{--bg:#111;--fg:#eee;--muted:#999;--line:#333;--accent:#6b8cff;--ok:#3fb950}}
body{background:var(--bg);color:var(--fg);font:14px/1.4 system-ui,sans-serif;margin:0 auto;max-width:1100px;padding:16px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:16px;margin:24px 0 6px;display:flex;justify-content:space-between}
p.m{color:var(--muted);margin:0 0 12px}.wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%}th,td{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
th{font-weight:600;color:var(--muted);font-size:12px}td.n{text-align:right;font-variant-numeric:tabular-nums}
input[type=number]{width:64px}a{color:var(--accent)}tr.done td{color:var(--muted);text-decoration:line-through}
.tot{font-variant-numeric:tabular-nums}.btn{font:inherit;border:1px solid var(--line);background:none;color:var(--fg);border-radius:6px;padding:2px 8px;cursor:pointer}
@media print{.btn,input[type=checkbox]{display:none}}
</style></head><body>
<h1>__TITLE__</h1>
<p class="m">For __BUILDS__ build(s). Enter what you already have; packs and totals update. Grand total: <b id="grand" class="tot"></b></p>
<div id="v"></div>
<script>
const D=__DATA__;
let saved={};try{saved=JSON.parse(localStorage.getItem("have:"+document.title)||"{}")}catch(e){}
for(const r of D){if(saved[r.id]!=null)r.have=saved[r.id]}
const E=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmt=(x,c)=>x==null?"":x.toFixed(2)+" "+c;
function calc(r){const rest=Math.max(0,r.need-r.have);const packs=Math.ceil(rest/r.pack-1e-9);return{rest,packs,cost:r.price==null?null:packs*r.price}}
function csvFor(kind,rows){const h=kind=="digikey"?["Digi-Key Part Number","Quantity","Customer Reference","Description"]:
 kind=="mouser"?["Mouser Part Number","Quantity","Customer Part Number","Description"]:["item","packs","pack_size","url"];
 const q=s=>'"'+String(s).replace(/"/g,'""')+'"';
 const L=rows.map(r=>{const c=calc(r);return kind=="digikey"||kind=="mouser"?[r.sku,c.packs*r.pack,r.id,r.label]:[r.label,c.packs,r.pack,r.url]}).filter(x=>x[1]>0);
 return [h,...L].map(l=>l.map(q).join(",")).join("\\n")+"\\n"}
function render(){const by={};for(const r of D)(by[r.vendor]=by[r.vendor]||[]).push(r);
 const g={};let html="";
 for(const [v,rows] of Object.entries(by)){const t={};let body="";
  for(const r of rows){const c=calc(r);if(c.cost!=null)t[r.cur]=(t[r.cur]||0)+c.cost;
   body+=`<tr class="${c.packs==0?"done":""}"><td><input type="checkbox" data-id="${E(r.id)}" ${c.packs==0?"checked":""} title="I have enough"></td>
   <td>${r.url?`<a href="${E(r.url)}" target="_blank" rel="noopener">${E(r.label)}</a>`:E(r.label)}<br><small>${E(r.id)}${r.sku?" · "+E(r.sku):""}</small></td>
   <td class="n">${+r.need.toFixed(3)} ${E(r.unit)}</td><td class="n"><input type="number" min="0" step="any" value="${r.have}" data-have="${E(r.id)}"></td>
   <td class="n">${c.packs}${r.pack>1?" × "+r.pack:""}</td><td class="n">${r.price==null?"":fmt(r.price,r.cur)}</td><td class="n">${fmt(c.cost,r.cur)}</td></tr>`}
  for(const [c,a] of Object.entries(t))g[c]=(g[c]||0)+a;
  const kind=rows[0].kind;
  html+=`<h2><span>${E(v)}</span><span class="tot">${Object.entries(t).map(([c,a])=>fmt(a,c)).join(" + ")||"unpriced"}
   <button class="btn" data-csv="${E(v)}">${kind=="digikey"||kind=="mouser"?kind+" upload CSV":"link list CSV"}</button></span></h2>
   <div class="wrap"><table><tr><th>have</th><th>item</th><th>need</th><th>have qty</th><th>packs to buy</th><th>pack price</th><th>line</th></tr>${body}</table></div>`}
 document.getElementById("v").innerHTML=html;
 document.getElementById("grand").textContent=Object.entries(g).map(([c,a])=>fmt(a,c)).join(" + ")||"unpriced"}
function save(){const s={};for(const r of D)s[r.id]=r.have;try{localStorage.setItem("have:"+document.title,JSON.stringify(s))}catch(e){}}
document.addEventListener("change",e=>{const t=e.target;
 if(t.dataset.have){const r=D.find(r=>r.id==t.dataset.have);r.have=Math.max(0,+t.value||0)}
 else if(t.dataset.id){const r=D.find(r=>r.id==t.dataset.id);r.have=t.checked?r.need:0}
 save();render()});
document.addEventListener("click",e=>{const v=e.target.dataset&&e.target.dataset.csv;if(!v)return;
 const rows=D.filter(r=>r.vendor==v);const b=new Blob([csvFor(rows[0].kind,rows)],{type:"text/csv"});
 const a=document.createElement("a");a.href=URL.createObjectURL(b);a.download=v.replace(/[^a-z0-9]+/gi,"_").toLowerCase()+".csv";a.click()});
render();
</script></body></html>
"""


def write_carts(
    plan: PurchasePlan, out_dir: Union[str, Path], *, title: str = "Purchase order"
) -> Dict[str, Path]:
    """Write every cart file for ``plan`` into ``out_dir``; returns name → path."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    files: Dict[str, str] = {
        "bom_by_vendor.csv": bom_by_vendor_csv(plan),
        "have.csv": have_csv(plan),
        "order.html": order_html(plan, title),
    }
    for v in plan.vendors:
        kind = vendor_kind(v.vendor)
        if kind == "digikey":
            files["digikey.csv"] = digikey_csv(v, plan)
            links = digikey_fastadd_urls(v)
            if links:
                files["digikey_cart_links.txt"] = (
                    "Open each link while signed in to Digi-Key (or not): it fills a new cart. Check it, then pay on Digi-Key.\n\n"
                    + "\n".join(links)
                    + "\n"
                )
        elif kind == "mouser":
            files["mouser.csv"] = mouser_csv(v, plan)
        else:
            stem = (
                re.sub(r"[^a-z0-9]+", "_", v.vendor.lower()).strip("_") or "unsourced"
            )
            files[f"links_{stem}.md"] = links_markdown(v)
            files[f"links_{stem}.csv"] = links_csv(v)
    written = {}
    for name, text in files.items():
        p = out / name
        p.write_text(text)
        written[name] = p
    return written
