"""Bitso public trades -> closed hourly BTC/MXN candles, resumable and read-only."""
import argparse
import csv
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

BOOK = "btc_mxn"
URL = "https://api.bitso.com/v3/trades/"
HOUR = 3600
NEEDED = 365 * 24 + 200
OHLC_URL = "https://bitso.com/api/v3/ohlc"
ALT_URL = "https://min-api.cryptocompare.com/data/v2/histohour"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(value, encoding="utf-8")
    os.replace(tmp, path)


def scan(upper, lower):
    return {"upper": upper, "lower": lower, "marker": None, "last_ts": None,
            "partial": None, "done": False, "exhausted": False}


def initial(upper):
    return {"version": 1, "market": BOOK, "source": URL, "anchor": upper,
            "tail_to": upper, "history": scan(upper, upper - NEEDED * HOUR),
            "tail": None, "bars": {}}


def parse_trade(row):
    if row["book"] != BOOK:
        raise ValueError("Mercado inesperado")
    tid = int(row["tid"])
    dt = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Fecha sin zona")
    ts = dt.timestamp()
    price, amount = Decimal(row["price"]), Decimal(row["amount"])
    if tid < 0 or not price.is_finite() or not amount.is_finite() or price <= 0 or amount <= 0:
        raise ValueError("Operación incoherente")
    return tid, ts, price, amount


def finish(scan_state, bars):
    p = scan_state["partial"]
    if p is None:
        return
    key = str(p["t"])
    row = [p[k] for k in ("o", "h", "l", "c", "v")]
    if key in bars and bars[key] != row:
        raise ValueError("Conflicto: vela previamente cerrada")
    bars[key] = row
    scan_state["partial"] = None


def consume(s, bars, page):
    """A page is validated before any mutation; inclusive marker is ignored once."""
    parsed = [parse_trade(row) for row in page]
    if parsed and parsed[0][0] == s["marker"]:
        parsed = parsed[1:]
    if not parsed:
        if page:
            raise ValueError("Paginación sin avance")
        s["exhausted"] = True
        return
    # Bitso orders timestamps descending, but IDs can be shuffled within a second.
    # Never consume the boundary timestamp of a full page: fetch the complete
    # group on the following request rather than risk skipping tied trades.
    if len({r[0] for r in parsed}) != len(parsed):
        raise ValueError("ID duplicado dentro de página")
    if any(b[1] > a[1] for a, b in zip(parsed, parsed[1:])):
        raise ValueError("Paginación fuera de orden temporal")
    parsed.sort(key=lambda r: (r[1], r[0]), reverse=True)
    if len(page) == 100:
        oldest = parsed[-1][1]
        parsed = [r for r in parsed if r[1] > oldest]
        if not parsed:
            raise ValueError("Página completa de un solo instante; no es posible paginar sin perder operaciones")
    prev_id, prev_ts = s["marker"], s["last_ts"]
    for tid, ts, price, amount in parsed:
        if prev_id is not None and (tid >= prev_id or ts > prev_ts):
            raise ValueError("Paginación fuera de orden o repetida")
        prev_id, prev_ts = tid, ts
    if s["marker"] is None and parsed[0][1] < s["upper"]:
        raise ValueError("El último trade no alcanza el límite superior: fuente posiblemente retrasada")
    for tid, ts, price, amount in parsed:
        s["marker"], s["last_ts"] = tid, ts
        if ts >= s["upper"]:
            continue
        if ts < s["lower"]:
            finish(s, bars)
            s["done"] = True
            return
        hour = int(ts // HOUR) * HOUR
        p = s["partial"]
        if p and hour != p["t"]:
            finish(s, bars)
            p = None
        if p is None:
            s["partial"] = {"t": hour, "o": str(price), "h": str(price),
                            "l": str(price), "c": str(price), "v": str(amount)}
        else:
            # Descending trade order: the first price is close, the last is open.
            p["o"] = str(price)
            p["h"] = str(max(Decimal(p["h"]), price))
            p["l"] = str(min(Decimal(p["l"]), price))
            p["v"] = str(Decimal(p["v"]) + amount)


class PublicTrades:
    def __init__(self):
        self.last = None

    def __call__(self, marker):
        if self.last is not None:
            time.sleep(max(0, 2.1 - (time.monotonic() - self.last)))
        params = {"book": BOOK, "sort": "desc", "limit": 100}
        if marker is not None:
            params["marker"] = str(marker)
        self.last = time.monotonic()
        req = urllib.request.Request(URL + "?" + urllib.parse.urlencode(params),
                                     headers={"User-Agent": "BTCMXN-Paper-Research/2.1"})
        with urllib.request.urlopen(req, timeout=15) as response:
            raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("Respuesta demasiado grande")
        obj = json.loads(raw)
        if obj.get("success") is not True or not isinstance(obj.get("payload"), list):
            raise ValueError("Respuesta API inválida")
        if len(obj["payload"]) > 100:
            raise ValueError("Página excede el límite")
        return obj["payload"]


def collect(state, upper, pages, fetch):
    """Tail and historical walks are independent; never publish the partial candle."""
    if upper < state["tail_to"]:
        raise ValueError("Fecha retrocedió")
    if state["tail"] is None and upper > state["tail_to"]:
        state["tail"] = scan(upper, state["tail_to"])
    used = 0
    error = None
    # Reserve at least half for backfill when both scans are pending.
    tail_budget = pages // 2 if not state["history"]["done"] and not state["history"]["exhausted"] else pages
    for name, budget in (("tail", tail_budget), ("history", pages)):
        s = state[name]
        if s is None or s["done"] or s["exhausted"]:
            continue
        for _ in range(min(budget, pages - used)):
            try:
                used += 1
                consume(s, state["bars"], fetch(s["marker"]))
            except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as exc:
                error = f"{type(exc).__name__}: {exc}"
                return used, error
            if s["done"] or s["exhausted"]:
                break
        if name == "tail" and s["done"]:
            state["tail_to"] = s["upper"]
            state["tail"] = None
    return used, error


def write_outputs(state, root, upper, pages, error):
    root.mkdir(parents=True, exist_ok=True)
    # The JSON checkpoint is canonical; derived CSV can always be reconstructed.
    atomic(root / "state.json", json.dumps(state, separators=(",", ":"), sort_keys=True))
    import io
    output = io.StringIO()
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["unix", "symbol", "open", "high", "low", "close", "Volume BTC"])
    bars = state["bars"]
    for t in sorted(map(int, bars)):
        writer.writerow([t, "BTC/MXN", *bars[str(t)]])
    # Only the latest contiguous window, ending at a recent closed hour, can feed V2.
    end = max(map(int, bars), default=0) + HOUR if bars else 0
    count = 0
    while str(end - (count + 1) * HOUR) in bars:
        count += 1
    ready = bool(end and 0 <= upper - end <= HOUR and count >= NEEDED and not error)
    atomic(root / "BTCMXN_1h.csv", output.getvalue())
    status = {
        "source": state["source"], "market": BOOK, "as_of_utc": iso(upper),
        "pages_requested": pages, "closed_candles": len(bars),
        "oldest_utc": iso(min(map(int, bars))) if bars else None,
        "latest_closed_end_utc": iso(end) if end else None,
        "contiguous_latest_hours": count, "required_hours": NEEDED,
        "ready_for_v2": ready, "history_exhausted": state["history"]["exhausted"],
        "tail_exhausted": bool(state["tail"] and state["tail"]["exhausted"]),
        "error": error,
        "supplemental_source": ALT_URL if state.get("supplemental") else None,
        "supplemental_hours_utc": [iso(int(t)) for t in sorted(state.get("supplemental",[]),key=int)],
        "missing_hours_utc": [iso(t) for t in range(upper-NEEDED*HOUR,upper,HOUR) if str(t) not in bars] if state["version"]==2 else [],
    }
    atomic(root / "status.json", json.dumps(status, indent=2) + "\n")
    report = ["# V2.1 — histórico BTC/MXN", "",
              f"- Fuente: {state['source']} (datos públicos, sin autenticación)",
              f"- Corte UTC: {status['as_of_utc']}",
              f"- Velas cerradas guardadas: {len(bars)}",
              f"- Primera vela UTC: {status['oldest_utc']}",
              f"- Último cierre UTC: {status['latest_closed_end_utc']}",
              f"- Horas consecutivas recientes: {count}/{NEEDED}",
              f"- Páginas consultadas: {pages}",
              f"- Listo para V2: {'SÍ' if ready else 'NO; faltan datos recientes y consecutivos'}",
              f"- Límite de histórico detectado: {status['history_exhausted']}",
              f"- Error de colección: {error or 'ninguno'}",
              f"- Horas recuperadas de fuente complementaria (Bitso exacto): {len(status['supplemental_hours_utc'])}",
              "- Sin órdenes reales. No se inventan ni interpolan velas faltantes."]
    atomic(root / "resumen.md", "\n".join(report) + "\n")
    print("\n".join(report))
    return ready


def parse_ohlc(payload, start, end, complete=True):
    """Validate native candles for UTC [start,end); never fill missing hours."""
    if not isinstance(payload, list):
        raise ValueError("OHLC: payload no es una lista")
    result = {}
    for row in payload:
        if row.get("book", BOOK) != BOOK:
            raise ValueError("OHLC: mercado inesperado")
        t = row["bucket_start_time"]
        if isinstance(t, str) and not t.isdigit():
            dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                raise ValueError("OHLC: timestamp sin zona")
            t = dt.timestamp()
        else:
            t = int(t)
            if t >= 10**12:
                t = t / 1000
        if t % HOUR or not start <= t <= end:
            raise ValueError("OHLC: hora fuera del intervalo o no alineada")
        if t == end:
            continue  # Some servers include the requested end.
        key = str(int(t))
        values = [Decimal(str(row[k])) for k in
                  ("first_rate", "max_rate", "min_rate", "last_rate", "volume")]
        o, h, l, c, v = values
        if not all(x.is_finite() for x in values) or not (0 < l <= min(o,c) <= max(o,c) <= h and v > 0):
            raise ValueError("OHLC: precios o volumen incoherentes")
        if key in result:
            raise ValueError("OHLC: timestamp duplicado")
        result[key] = [format(x, "f") for x in values]
    expected = {str(t) for t in range(start,end,HOUR)}
    if complete and set(result) != expected:
        raise ValueError(f"OHLC: cobertura incompleta ({len(result)}/{len(expected)} horas)")
    return result


class PublicOHLC:
    def __init__(self):
        self.last = None
        self.recovered = set()
        self.problem = {}
    def request(self,start,end):
        if self.last is not None:
            time.sleep(max(0,2.1-(time.monotonic()-self.last)))
        url = OHLC_URL + "?" + urllib.parse.urlencode({
            "book":BOOK, "time_bucket":HOUR, "start":start*1000, "end":end*1000})
        req = urllib.request.Request(url, headers={"User-Agent":"BTCMXN-Paper-Research/2.2","Accept":"application/json"})
        self.last = time.monotonic()
        with urllib.request.urlopen(req,timeout=30) as response:
            raw = response.read(5_000_001)
        if len(raw)>5_000_000:
            raise ValueError("OHLC: respuesta demasiado grande")
        obj = json.loads(raw)
        if obj.get("success") is not True:
            raise ValueError("OHLC: API no confirmó éxito")
        return parse_ohlc(obj["payload"],start,end,complete=False)

    def alternative(self,t,anchors):
        # Same exchange/pair only, conversion disabled; two native neighbors
        # must match exactly before trusting the missing candle.
        params = {"fsym":"BTC","tsym":"MXN","e":"Bitso","tryConversion":"false","limit":3,"toTs":t+HOUR}
        req = urllib.request.Request(ALT_URL+"?"+urllib.parse.urlencode(params),headers={"Accept":"application/json","User-Agent":"BTCMXN-Paper-Research/2.2"})
        with urllib.request.urlopen(req,timeout=20) as response:
            obj = json.loads(response.read(1_000_001))
        if obj.get("Response")!="Success":
            raise ValueError("Fuente complementaria no disponible")
        rows = {}
        for r in obj["Data"]["Data"]:
            if r.get("conversionType","direct") not in ("direct","force_direct"):
                raise ValueError("Fuente complementaria usa conversión")
            key=str(int(r["time"]))
            vals=[Decimal(str(r[k])) for k in ("open","high","low","close","volumefrom")]
            o,h,l,c,v=vals
            if all(x.is_finite() for x in vals) and 0<l<=min(o,c)<=max(o,c)<=h and v>0:
                rows[key]=vals
        for neighbor in (t-HOUR,t+HOUR):
            key=str(neighbor)
            if key not in anchors or key not in rows or [Decimal(x) for x in anchors[key]]!=rows[key]:
                raise ValueError("Fuente complementaria no coincide con ambas velas vecinas de Bitso")
        key=str(t)
        if key not in rows:
            raise ValueError("Fuente complementaria no contiene la hora")
        return [format(x,"f") for x in rows[key]]

    def __call__(self,start,end):
        result = self.request(start,end)
        missing = sorted(set(range(start,end,HOUR)) - {int(k) for k in result})
        for t in missing[:10]:
            key=str(t)
            try:
                retry = self.request(t-HOUR,t+2*HOUR)
                if key in retry:
                    result[key] = retry[key]
                else:
                    result[key] = self.alternative(t,{**result,**retry})
                    self.recovered.add(key)
            except (OSError,ValueError,KeyError,TypeError,InvalidOperation) as exc:
                self.problem[key]=str(exc)
        return result


def direct_state(upper):
    s = initial(upper)
    s.update(version=2, source=OHLC_URL)
    return s


def collect_ohlc(s,upper,fetch,pages=100):
    """Backfill in bounded chunks, newest first; only verified closed hours."""
    lower = upper - NEEDED*HOUR
    bars = s["bars"]
    # Refresh the latest closed hour each run, ensuring source is still available.
    # Older verified hours are immutable unless explicitly reimported.
    missing = [t for t in range(lower,upper,HOUR) if str(t) not in bars]
    if upper-HOUR not in missing:
        missing.append(upper-HOUR)
    used = 0
    gaps = []
    while missing and used < pages:
        end = missing[-1]+HOUR
        start = end-HOUR
        while len(missing)>1 and missing[-2]==start-HOUR and end-start<500*HOUR:
            missing.pop()
            start-=HOUR
        missing.pop()
        try:
            used+=1
            verified = fetch(start,end)
            for key,value in verified.items():
                if key in bars and [Decimal(x) for x in bars[key]] != [Decimal(x) for x in value]:
                    raise ValueError("OHLC: modificación de vela cerrada, requiere revisión")
            bars.update(verified)
            gaps.extend(t for t in range(start,end,HOUR) if str(t) not in verified)
            s["supplemental"] = sorted(set(s.get("supplemental",[])) | getattr(fetch,"recovered",set()),key=int)
        except (OSError,ValueError,KeyError,TypeError,InvalidOperation) as exc:
            return used, f"{type(exc).__name__}: {exc}"
    # Keep bounded history; never mix sources.
    s["bars"] = {k:v for k,v in bars.items() if lower<=int(k)<upper}
    s["tail_to"] = upper
    s["supplemental"] = [k for k in s.get("supplemental",[]) if k in s["bars"]]
    if gaps:
        t=gaps[0]
        reason=getattr(fetch,"problem",{}).get(str(t),"sin dato verificable")
        return used,f"OHLC: {len(gaps)} horas faltantes; primera {iso(t)}; {reason}"
    return used,None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=Path("historico"))
    p.add_argument("--pages", type=int, default=100)
    a = p.parse_args()
    if not 1 <= a.pages <= 100:
        p.error("Páginas: 1 a 100 por ejecución")
    # Five-minute publication buffer; never include open candles.
    upper = int((time.time() - 300) // HOUR) * HOUR
    cp = a.root / "state.json"
    state = json.loads(cp.read_text()) if cp.exists() else initial(upper)
    if state["market"] != BOOK or state["version"] not in (1,2):
        raise ValueError("Checkpoint incompatible")
    if state["version"] == 2 and state["source"] != OHLC_URL:
        raise ValueError("Fuente de checkpoint incompatible")
    direct = state if state["version"] == 2 else direct_state(upper)
    pages,error = collect_ohlc(direct,upper,PublicOHLC(),a.pages)
    # Keep the old checkpoint only if the new source provided no verified data.
    if direct["bars"]:
        state=direct
    write_outputs(state,a.root,upper,pages,error)


if __name__ == "__main__":
    main()
