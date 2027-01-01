"""Backtest BTC/MXN Bitso OHLCV. No authenticated API or real orders."""
import argparse, csv, hashlib, io, json, math, statistics, urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path

URL = "https://www.cryptodatadownload.com/cdd/Bitso_BTCMXN_1h.csv"
INITIAL, LIMIT, RESERVE = 200., 100., 100.
HOUR = 3600
@dataclass(frozen=True)
class Bar:
    t: int
    o: float
    h: float
    l: float
    c: float
    v: float

def read_csv(raw):
    lines=raw.decode("utf-8-sig").splitlines()
    idx=next((i for i,l in enumerate(lines) if {"open","high","low","close"}.issubset({x.strip().lower() for x in next(csv.reader([l]))})),None)
    if idx is None: raise ValueError("CSV sin cabecera OHLC")
    result={}
    for row in csv.DictReader(lines[idx:]):
        r={k.strip().lower():v.strip() for k,v in row.items() if k and v is not None}
        if not r.get("open"): continue
        symbol=r.get("symbol","BTC/MXN").upper().replace("/","").replace("_","").replace("-","")
        if symbol!="BTCMXN": raise ValueError("Mercado distinto a BTC/MXN")
        if r.get("unix"):
            t=int(float(r["unix"]))
            if t>10**12: t//=1000
        else:
            date=r["date"]
            try:
                d=datetime.fromisoformat(date.replace("Z","+00:00"))
            except ValueError:
                d=datetime.strptime(date,"%Y-%m-%d %I-%p")
            t=int((d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp())
        vol=next((r[k] for k in ("volume btc","volumefrom","volume") if k in r),None)
        if vol is None: raise ValueError("Falta volumen BTC")
        b=Bar(t,*(float(r[k]) for k in ("open","high","low","close")),float(vol))
        if t%HOUR or not all(math.isfinite(x) for x in (b.o,b.h,b.l,b.c,b.v)) or not 0<b.l<=min(b.o,b.c)<=max(b.o,b.c)<=b.h or b.v<0:
            raise ValueError(f"Vela incoherente: {t}")
        if t in result and result[t]!=b: raise ValueError("Duplicado OHLC conflictivo")
        result[t]=b
    return [result[t] for t in sorted(result)]

def window(bars, end=None, days=365):
    now=int(datetime.now(timezone.utc).timestamp())
    end=int(end.timestamp())//HOUR*HOUR if end else now//HOUR*HOUR
    if end>now: raise ValueError("Fecha final futura")
    start=end-days*24*HOUR
    # 200 hourly bars warm up indicators, never traded.
    selected=[b for b in bars if start-200*HOUR<=b.t<end]
    expected=days*24+200
    if len(selected)!=expected or selected[0].t!=start-200*HOUR or selected[-1].t!=end-HOUR or any(b.t-a.t!=HOUR for a,b in zip(selected,selected[1:])):
        raise ValueError("Historial incompleto o desactualizado para ventana solicitada; no se rellenan huecos. Usa --end solo para una fecha histórica explícita.")
    return selected,200

def ema(xs,n):
    y=xs[0]; a=2/(n+1); out=[]
    for x in xs:
        y+=a*(x-y); out.append(y)
    return out

def rsis(xs,n=14):
    out=[None]*len(xs)
    if len(xs)<=n:return out
    ds=[b-a for a,b in zip(xs,xs[1:])]
    g=sum(max(d,0) for d in ds[:n])/n; l=sum(max(-d,0) for d in ds[:n])/n
    for i in range(n,len(xs)):
        if i>n:
            d=ds[i-1]; g=(g*(n-1)+max(d,0))/n; l=(l*(n-1)+max(-d,0))/n
        out[i]=50 if g==l==0 else 100 if l==0 else 100-100/(1+g/l)
    return out

def signals(bars):
    c=[b.c for b in bars]; e20=ema(c,20); e50=ema(c,50); e200=ema(c,200); r=rsis(c)
    s={k:[False]*len(bars) for k in ("ruptura","rebote_rsi","cruce_ema")}
    for i in range(200,len(bars)):
        b=bars[i]; prev=bars[i-1]; look=bars[i-24:i]
        resistance=max(x.h for x in look); support=min(x.l for x in look)
        s["ruptura"][i]=b.c>resistance*1.001 and e20[i]>e50[i] and b.v>statistics.mean(x.v for x in look)
        s["rebote_rsi"][i]=b.l<=support*1.005 and b.c>prev.c and r[i-1]<=35<r[i]
        s["cruce_ema"][i]=e20[i-1]<=e50[i-1] and e20[i]>e50[i] and b.c>e200[i]
    return s

def run(bars, signal, start, end, target=.08, stop=.03, fee=.0078, friction=.0015):
    if not (0<stop<1 and target>0 and 0<=fee<1 and 0<=friction<1): raise ValueError("Costes o umbrales inválidos")
    cash=INITIAL; pos=None; trades=[]; curve=[INITIAL]; fees=0.; peak=INITIAL; dd=0.
    for i in range(start,end):
        b=bars[i]; exited=False
        # execution happens at next open, never at signal candle close
        if pos is None and i>start and signal[i-1] and end-i>=48:
            budget=min(LIMIT,max(0.,cash-RESERVE))
            if budget>=10:
                entry=b.o*(1+friction); qty=math.floor(budget/(1+fee)/entry*1e8)/1e8
                if qty>0:
                    cost=qty*entry*(1+fee); f=qty*entry*fee
                    cash-=cost; fees+=f
                    pos=(i,entry,qty,cost,f)
        if pos:
            j,entry,qty,cost,buyfee=pos; st=entry*(1-stop); tp=entry*(1+target)
            # gap stop uses the lower opening price; if both touched, stop wins.
            raw=None; reason=None
            if b.o<=st: raw,reason=b.o,"gap_stop"
            elif i-j>=168: raw,reason=b.o,"plazo"
            elif b.l<=st: raw,reason=st,"stop"
            elif b.h>=tp: raw,reason=tp,"objetivo"
            elif i==end-1: raw,reason=b.c,"fin_periodo"
            if raw is not None:
                price=raw*(1-friction); gross=price*qty; f=gross*fee; net=gross-f
                cash+=net; fees+=f
                trades.append(dict(entry_utc=iso(bars[j].t),exit_utc=iso(b.t),entry=entry,exit=price,cost=cost,qty=qty,pnl=net-cost,fees=buyfee+f,reason=reason))
                pos=None
        equity=cash+(pos[2]*b.c*(1-friction)*(1-fee) if pos else 0.)
        peak=max(peak,equity); dd=max(dd,(peak-equity)/peak); curve.append(equity)
    pnl=[t["pnl"] for t in trades]; n=len(pnl)
    wins=sum(p>0 for p in pnl); gains=sum(p for p in pnl if p>0); losses=-sum(p for p in pnl if p<0)
    return dict(net_mxn=round(cash-INITIAL,6),return_pct=round((cash/INITIAL-1)*100,4),trades=n,win_pct=round(wins/n*100,2) if n else None,fees_mxn=round(fees,6),max_drawdown_pct=round(dd*100,4),profit_factor=round(gains/losses,4) if losses else None,trade_log=trades,curve=curve)

def iso(t): return datetime.fromtimestamp(t,timezone.utc).isoformat()

def evaluate(bars,start,fee,friction):
    split=start+int((len(bars)-start)*.7); sig=signals(bars)
    # Fixed grid, select ONLY on training. Validation reported for all but no reselection.
    candidates=[]
    for name,s in sig.items():
        for target,stop in ((.06,.03),(.08,.03),(.10,.04)):
            train=run(bars,s,start,split,target,stop,fee,friction)
            candidates.append((name,target,stop,train))
    def score(c):
        t=c[3]; return t["net_mxn"]/(1+t["max_drawdown_pct"])
    eligible=[c for c in candidates if c[3]["trades"]>=10 and c[3]["net_mxn"]>0]
    choice=max(eligible,key=score)[:3] if eligible else None
    results=[]
    for name,target,stop,t in candidates:
        s=sig[name]; val=run(bars,s,split,len(bars),target,stop,fee,friction)
        stressed=run(bars,s,split,len(bars),target,stop,fee,friction*2)
        results.append(dict(strategy=name,target=target,stop=stop,selected=(name,target,stop)==choice,train=t,validation=val,stress=stressed))
    return results,choice,split

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--csv",type=Path,help="CSV horario BTC/MXN de Bitso; sin archivo descarga proveedor público")
    p.add_argument("--end",help="Fin exclusivo UTC ISO (por defecto hora actual)")
    p.add_argument("--days",type=int,default=365)
    p.add_argument("--fee",type=float,default=.0078)
    p.add_argument("--friction",type=float,default=.0015)
    p.add_argument("--out",type=Path,default=Path("resultados_v2"))
    a=p.parse_args()
    if a.days<120: p.error("Mínimo 120 días")
    raw=a.csv.read_bytes() if a.csv else urllib.request.urlopen(urllib.request.Request(URL,headers={"User-Agent":"PaperBacktest/2.0"}),timeout=60).read(30_000_001)
    if len(raw)>30_000_000: raise ValueError("CSV demasiado grande")
    end=datetime.fromisoformat(a.end.replace("Z","+00:00")) if a.end else None
    if end and end.tzinfo is None: raise ValueError("--end requiere zona UTC")
    all_bars=read_csv(raw)
    if not all_bars: raise ValueError("Historial vacío")
    if end is None:
        current=int(datetime.now(timezone.utc).timestamp())//HOUR*HOUR
        latest=max((b.t+HOUR for b in all_bars if b.t+HOUR<=current),default=0)
        if current-latest>7*24*HOUR: raise ValueError("Historial público desactualizado más de siete días; especifica --end si deseas evaluar un periodo histórico")
        end=datetime.fromtimestamp(latest,timezone.utc)
    bars,start=window(all_bars,end,a.days)
    rows,choice,split=evaluate(bars,start,a.fee,a.friction)
    a.out.mkdir(parents=True,exist_ok=True)
    meta=dict(source=str(a.csv) if a.csv else URL,sha256=hashlib.sha256(raw).hexdigest(),train_start=iso(bars[start].t),validation_start=iso(bars[split].t),end_exclusive=iso(bars[-1].t+HOUR),fee=a.fee,friction=a.friction,choice=choice,results=rows)
    (a.out/"resultados.json").write_text(json.dumps(meta,indent=2,allow_nan=False),encoding="utf8")
    cols=["strategy","target","stop","selected","period","net_mxn","return_pct","trades","win_pct","fees_mxn","max_drawdown_pct","profit_factor"]
    with (a.out/"comparativa.csv").open("w",newline="",encoding="utf8") as f:
        w=csv.DictWriter(f,cols); w.writeheader()
        for row in rows:
            for period in ("train","validation","stress"):
                w.writerow({**{k:row[k] for k in cols[:4]},"period":period,**{k:row[period][k] for k in cols[5:]}})
    lines=["# BTC/MXN V2: backtest (simulación)", "",f"Fuente: {meta['source']}",f"Entrenamiento: {meta['train_start']} a {meta['validation_start']} (exclusivo)",f"Validación hasta {meta['end_exclusive']} (exclusivo)",f"Comisión por lado: {a.fee:.2%}; fricción por lado: {a.friction:.2%}.",f"Selección SOLO entrenamiento: {choice or 'Ningún candidato elegible'}", "", "| Estrategia | TP/SL | Entren. MXN | Valid. MXN | Ops valid. | DD valid. | Estrés MXN |","|---|---:|---:|---:|---:|---:|---:|"]
    for r in rows:
        v=r["validation"]; lines.append(f"| {r['strategy']}{' ★' if r['selected'] else ''} | {r['target']:.0%}/{r['stop']:.0%} | {r['train']['net_mxn']:+.2f} | {v['net_mxn']:+.2f} | {v['trades']} | {v['max_drawdown_pct']:.2f}% | {r['stress']['net_mxn']:+.2f} |")
    chosen=next((r for r in rows if r["selected"]),None)
    valid=chosen and chosen["validation"]["trades"]>=10 and chosen["validation"]["net_mxn"]>0 and chosen["stress"]["net_mxn"]>0
    lines += ["", "Resultado: candidato supera filtros exploratorios; requiere paper trading independiente." if valid else "Resultado: evidencia insuficiente para avanzar; no seleccionar otra estrategia mirando la validación.", "No son órdenes ni pronóstico. DD medido en cierres horarios; ejecución simulada y conservadora, sin liquidez real. Los nueve resultados de validación son informativos; no reajustar usando este periodo."]
    report="\n".join(lines)+"\n"; (a.out/"resumen.md").write_text(report,encoding="utf8"); print(report)
if __name__=="__main__": main()
