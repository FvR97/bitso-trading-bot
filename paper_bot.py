"""Paper trading BTC/MXN. Datos públicos GET; no operaciones reales."""
import argparse
import csv
import json
import math
import os
import statistics
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

URL = "https://bitso.com/api/v3/ticker?book=btc_mxn"
INITIAL = 200.0
MAX_TRADE = 100.0
FEE = 0.0078
TARGET = 0.08
STOP = 0.03
TRIAL = timedelta(days=7)
MAX_SPREAD = 0.005

def clock():
    return datetime.now(timezone.utc)

def stamp(t):
    return t.isoformat()

def dt(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("Fecha sin zona horaria")
    return t.astimezone(timezone.utc)

def quote(payload, now):
    if payload.get("success") is not True or not isinstance(payload.get("payload"), dict):
        raise ValueError("Respuesta inválida de Bitso")
    p = payload["payload"]
    if p.get("book") != "btc_mxn":
        raise ValueError("Mercado inesperado")
    q = {k: float(p[k]) for k in ("last", "bid", "ask", "high", "low", "volume")}
    if any(not math.isfinite(v) for v in q.values()):
        raise ValueError("Dato no finito")
    if min(q[k] for k in ("last", "bid", "ask", "high", "low")) <= 0 or q["bid"] > q["ask"] or q["low"] > q["high"] or q["volume"] < 0:
        raise ValueError("Cotización incoherente")
    t = dt(p["created_at"])
    if not -30 <= (now-t).total_seconds() <= 300:
        raise ValueError("Cotización fuera de ventana de frescura (5 minutos)")
    q["time"] = stamp(t)
    return q

def fetch():
    req = Request(URL, headers={"User-Agent":"BTC-MXN-Paper-Simulator/1.0", "Accept":"application/json"}, method="GET")
    with urlopen(req, timeout=20) as response:
        return quote(json.load(response), clock())

def initial(now):
    return {"version":1, "started":stamp(now), "cash":INITIAL, "position":None,
            "trades":[], "quotes":[], "finished":False, "reason":"Inicio"}

def signal(history, q):
    t = dt(q["time"])
    prev = [x for x in history if dt(x["time"]) < t]
    day = [x for x in prev if t-dt(x["time"]) <= timedelta(hours=24)]
    short = [x for x in day if t-dt(x["time"]) <= timedelta(hours=4)]
    # These are sampled prices, not exchange OHLC candles.
    if len(day) < 70 or len(short) < 12 or t-dt(day[0]["time"]) < timedelta(hours=22):
        return False, "Calentamiento: falta historial propio de 24 h"
    if max((dt(b["time"])-dt(a["time"])).total_seconds() for a,b in zip(day,day[1:]+[q])) > 2700:
        return False, "Historial discontinuo: evitar señal"
    if (q["ask"]-q["bid"])/q["ask"] > MAX_SPREAD:
        return False, "Spread superior a 0.5%"
    resistance = max(x["last"] for x in short)
    ma4 = statistics.mean(x["last"] for x in short)
    ma24 = statistics.mean(x["last"] for x in day)
    if q["last"] > resistance*1.001 and ma4 > ma24:
        return True, "Ruptura de máximo muestreado 4 h con media 4 h sobre media 24 h"
    return False, "Sin ruptura alcista de 4 h confirmada por medias muestreadas"

def buy(s,q):
    budget = min(MAX_TRADE, s["cash"]-100)
    if budget < 99.99:  # conservar 100 MXN y no reponer pérdidas
        return False
    qty = math.floor((budget/(1+FEE)/q["ask"])*1e8)/1e8
    cost = qty*q["ask"]
    fee = cost*FEE
    total = cost+fee
    if qty <= 0 or total > budget:
        return False
    s["cash"] -= total
    s["position"] = {"qty":qty,"entry":q["ask"],"time":q["time"],"cost":total,"fee":fee}
    s["trades"].append({"time":q["time"],"side":"COMPRA","price":q["ask"],"btc":qty,"fee":fee,
                        "cash_flow":-total,"realized_pnl":None,"reason":s["reason"]})
    return True

def sell(s,q,reason):
    p=s["position"]
    gross=p["qty"]*q["bid"]
    fee=gross*FEE
    net=gross-fee
    s["cash"]+=net
    s["trades"].append({"time":q["time"],"side":"VENTA","price":q["bid"],"btc":p["qty"],"fee":fee,
                        "cash_flow":net,"realized_pnl":net-p["cost"],"reason":reason})
    s["position"]=None
    s["reason"]=reason

def step(s,q):
    if s["finished"]:
        return s
    t=dt(q["time"])
    if s["quotes"] and t<=dt(s["quotes"][-1]["time"]):
        return s
    elapsed=t-dt(s["started"])
    p=s["position"]
    if elapsed>=TRIAL:
        if p:
            sell(s,q,"Fin de prueba: liquidación virtual")
        s["finished"]=True
        s["reason"]="Fin de prueba de 7 días"
    elif p:
        age=t-dt(p["time"])
        if q["bid"]<=p["entry"]*(1-STOP):
            sell(s,q,"Stop virtual observado")
        elif q["bid"]>=p["entry"]*(1+TARGET):
            sell(s,q,"Objetivo virtual observado")
        elif age>=timedelta(days=7):
            sell(s,q,"Plazo máximo")
        else:
            s["reason"]="Mantener posición virtual"
    elif elapsed>=TRIAL-timedelta(days=2):
        s["reason"]="Sin entradas nuevas en las últimas 48 h de prueba"
    elif s["cash"] < 199.99:
        s["reason"]="Pausa: no se arriesga reserva ni se repone pérdida"
    else:
        go,s["reason"]=signal(s["quotes"],q)
        if go:
            buy(s,q)
    s["quotes"].append(q)
    return s

def atomic(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=path.parent,delete=False) as f:
        f.write(content)
        tmp=f.name
    os.replace(tmp,path)

def save(folder,s):
    import io
    # JSON is authoritative; CSV/Markdown are projections rebuilt each run.
    atomic(folder/"estado.json",json.dumps(s,ensure_ascii=False,indent=2,allow_nan=False)+"\n")
    for name,key,fields in [
        ("operaciones.csv","trades",["time","side","price","btc","fee","cash_flow","realized_pnl","reason"]),
        ("cotizaciones.csv","quotes",["time","last","bid","ask","high","low","volume"])]:
        buf=io.StringIO()
        w=csv.DictWriter(buf,fieldnames=fields)
        w.writeheader()
        w.writerows(s[key])
        atomic(folder/name,buf.getvalue())
    last=s["quotes"][-1]
    pos=s["position"]
    mark=pos["qty"]*last["bid"]*(1-FEE) if pos else 0
    equity=s["cash"]+mark
    pnl=sum(x["realized_pnl"] or 0 for x in s["trades"])
    fees=sum(x["fee"] for x in s["trades"])
    lines=["# BTC/MXN — SIMULACIÓN (no dinero real)","",
           f"- Fecha de cotización UTC: {last['time']}", f"- Último BTC: MXN {last['last']:,.2f}",
           f"- Efectivo virtual: MXN {s['cash']:,.2f}",f"- BTC virtual (valor neto de salida): MXN {mark:,.2f}",
           f"- Patrimonio estimado: MXN {equity:,.2f}",f"- Resultado total estimado: MXN {equity-INITIAL:+,.2f}",
           f"- Resultado realizado: MXN {pnl:+,.2f}",f"- Comisiones virtuales acumuladas: MXN {fees:,.2f}",
           f"- Estado: {s['reason']}",f"- Prueba terminada: {'Sí' if s['finished'] else 'No'}",
           f"- Muestras: {len(s['quotes'])}; órdenes simuladas: {len(s['trades'])}"]
    if pos:
        lines += [f"- Entrada virtual: {pos['entry']:,.2f}",f"- Stop simulado: {pos['entry']*(1-STOP):,.2f}",
                  f"- Objetivo simulado: {pos['entry']*(1+TARGET):,.2f}"]
    lines += ["","Fuente: API pública de Bitso. Evaluación discreta; sin garantía de ejecución o rendimiento."]
    atomic(folder/"resumen.md","\n".join(lines)+"\n")
    print("\n".join(lines))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data",type=Path,default=Path("datos"))
    args=parser.parse_args()
    file=args.data/"estado.json"
    try:
        s=json.loads(file.read_text(encoding="utf8")) if file.exists() else initial(clock())
        if s.get("version")!=1:
            raise ValueError("Versión de estado no compatible")
        if s["finished"]:
            print("Prueba concluida; no se realizan más evaluaciones.")
            return 0
        q=fetch()
        step(s,q)
        if s["quotes"]:
            save(args.data,s)
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}. No hay orden simulada nueva; revisar datos y estado antes de continuar.")
        return 1

if __name__=="__main__":
    raise SystemExit(main())
