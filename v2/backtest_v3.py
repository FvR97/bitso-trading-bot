"""V3 research and prospective paper validation. No account or order access."""
import argparse, hashlib, json, math, statistics, unittest
from datetime import datetime, timezone
from pathlib import Path
from backtest import Bar, read_csv, window, contiguous_segments, ema, iso, HOUR

CUTOFF = int(datetime.fromisoformat("2027-01-01T20:00:00+00:00").timestamp())
INITIAL, LIMIT, RESERVE, RISK = 200., 100., 100., 2.
FEE, FRICTION, MAX_HOLD = .0078, .0015, 168
CANDIDATES = [("ruptura",1.5,2.),("ruptura",2.,2.5),("retroceso",1.5,2.),("retroceso",2.,2.5)]

def aggregate(bars,n):
    """Only complete aligned UTC groups; no interpolation."""
    groups = {}
    for b in bars:
        t=b.t//(n*HOUR)*(n*HOUR)
        groups.setdefault(t,[]).append(b)
    return [Bar(t,bs[0].o,max(b.h for b in bs),min(b.l for b in bs),bs[-1].c,sum(b.v for b in bs))
            for t,bs in groups.items() if len(bs)==n and bs[0].t==t
            and all(b.t-a.t==HOUR for a,b in zip(bs,bs[1:]))]

def setup(bars):
    """Return signal and ATR indexed by hourly signal close; use only closed bars."""
    out={}
    for a,b in contiguous_segments(bars):
        segment=bars[a:b]; four=aggregate(segment,4); daily=aggregate(segment,24)
        if len(daily)<50 or len(four)<50: continue
        dc=[x.c for x in daily]; d20=ema(dc,20); d50=ema(dc,50)
        fc=[x.c for x in four]; f20=ema(fc,20); f50=ema(fc,50)
        tr=[max(x.h-x.l,abs(x.h-four[i-1].c),abs(x.l-four[i-1].c)) if i else x.h-x.l for i,x in enumerate(four)]
        j=-1
        index={x.t:a+i for i,x in enumerate(segment)}
        for i in range(50,len(four)):
            x=four[i]; close=x.t+4*HOUR
            while j+1<len(daily) and daily[j+1].t+24*HOUR<=close: j+=1
            if j<49 or not (dc[j]>d20[j]>d50[j] and d20[j]>d20[j-5] and f20[i]>f50[i]): continue
            atr=statistics.mean(tr[i-13:i+1])
            prev=four[i-1]
            br=x.c>max(z.h for z in four[i-12:i]) and x.v>statistics.mean(z.v for z in four[i-20:i])
            pb=x.l<=f20[i]*1.005 and x.c>max(f20[i],prev.h) and x.c>x.o
            if atr>0 and (br or pb): out[index[close-HOUR]]=(br,pb,atr)
    return out

def wilson_lower(w,n):
    if not n:return None
    p=w/n; z=1.96
    return (p+z*z/(2*n)-z*math.sqrt(p*(1-p)/n+z*z/(4*n*n)))/(1+z*z/n)

def run(bars,signals,start,end,candidate,friction=FRICTION):
    kind,mult,rr=candidate
    cash=INITIAL; pos=None; peak=INITIAL; dd=0.; fees=0.; trades=[]
    # Disallow entries whose complete 7-day holding window crosses a missing hour.
    last={}
    for a,b in contiguous_segments(bars):
        for i in range(a,b): last[i]=b
    for i in range(start,end):
        x=bars[i]
        if pos and i and x.t-bars[i-1].t!=HOUR: raise ValueError("Posicion cruza hueco")
        if pos is None and i>start and min(end,last[i])-i>MAX_HOLD and i-1 in signals:
            br,pb,atr=signals[i-1]
            if (br if kind=="ruptura" else pb) and x.t-bars[i-1].t==HOUR:
                entry=x.o*(1+friction); dist=max(mult*atr,.015*entry)
                if dist<=.05*entry:
                    st=entry-dist
                    unit_cost=entry*(1+FEE)
                    loss=unit_cost-st*(1-friction)*(1-FEE)
                    tp=(unit_cost+rr*loss)/((1-friction)*(1-FEE))
                    # Cost-aware target, bounded to a 12% price move.
                    if loss>0 and tp<=entry*1.12:
                        budget=min(LIMIT,max(0,cash-RESERVE),RISK*unit_cost/loss)
                        qty=math.floor(budget/unit_cost*1e8)/1e8
                        if budget>=10 and qty>0:
                            cost=qty*unit_cost; bf=qty*entry*FEE
                            cash-=cost; fees+=bf
                            pos=(i,entry,st,tp,qty,cost,bf,qty*loss)
        if pos:
            j,entry,st,tp,qty,cost,bf,planned=pos; raw=None; reason=None
            if x.o<=st: raw,reason=x.o,"gap_stop"
            elif x.t-bars[j].t>=MAX_HOLD*HOUR: raw,reason=x.o,"plazo"
            elif x.l<=st: raw,reason=st,"stop"
            elif x.h>=tp: raw,reason=tp,"objetivo"
            if raw is not None:
                price=raw*(1-friction); gross=price*qty; f=gross*FEE
                net=gross-f; cash+=net; fees+=f
                trades.append(dict(entry_utc=iso(bars[j].t),exit_utc=iso(x.t),entry=entry,exit=price,cost=cost,
                    planned_loss=planned,pnl=net-cost,fees=bf+f,reason=reason))
                pos=None
        equity=cash+(pos[4]*x.c*(1-friction)*(1-FEE) if pos else 0.)
        peak=max(peak,equity); dd=max(dd,(peak-equity)/peak)
    if pos: raise ValueError("Posicion sin cerrar en ventana de evaluacion")
    n=len(trades); w=sum(t["pnl"]>0 for t in trades)
    l=wilson_lower(w,n)
    return dict(net_mxn=round(cash-INITIAL,4),trades=n,wins=w,win_pct=round(100*w/n,2) if n else None,
        wilson95_lower_pct=round(100*l,2) if l is not None else None,
        max_drawdown_pct=round(100*dd,3),fees_mxn=round(fees,4),trade_log=trades)

def research(bars):
    b,start=window(bars,datetime.fromtimestamp(CUTOFF,timezone.utc),365,True)
    split_at=b[start].t+int(365*24*.7)*HOUR
    split=next(i for i,x in enumerate(b) if x.t>=split_at)
    sig=setup(b); rows=[]
    for c in CANDIDATES:
        train=run(b,sig,start,split,c)
        valid=run(b,sig,split,len(b),c)
        stress=run(b,sig,split,len(b),c,FRICTION*2)
        rows.append(dict(candidate=list(c),train=train,validation=valid,stress=stress))
    eligible=[r for r in rows if r["train"]["trades"]>=10 and r["train"]["net_mxn"]>0 and r["train"]["max_drawdown_pct"]<=10]
    chosen=max(eligible,key=lambda r:r["train"]["net_mxn"]/(1+r["train"]["max_drawdown_pct"])) if eligible else None
    # Selection only by training; no replacement after validation.
    locked=chosen if chosen and chosen["validation"]["trades"]>=10 and chosen["validation"]["net_mxn"]>0 and chosen["stress"]["net_mxn"]>0 and chosen["validation"]["max_drawdown_pct"]<=10 else None
    return rows,locked

def forward(bars,locked):
    if not locked:return {"status":"sin candidato aprobado","approved":False}
    # Keep the fixed date. Never move the cutoff or change the candidate.
    if not bars or bars[0].t>=CUTOFF-50*24*HOUR or not any(x.t==CUTOFF for x in bars):
        return {"status":"faltan datos prospectivos o calentamiento","approved":False}
    start=next(i for i,x in enumerate(bars) if x.t>=CUTOFF)
    end=bars[-1].t+HOUR
    closed_days=(end-CUTOFF)/86400
    observed=len(bars)-start; expected=(end-CUTOFF)//HOUR
    if expected-observed>min(24,.005*expected):
        return {"status":"cobertura prospectiva insuficiente","approved":False}
    sig=setup(bars); c=locked["candidate"]
    r=run(bars,sig,start,len(bars),c); s=run(bars,sig,start,len(bars),c,FRICTION*2)
    lower=wilson_lower(r["wins"],r["trades"])
    approved=bool(closed_days>=180 and r["trades"]>=50 and lower is not None and lower>=.8
                  and r["net_mxn"]>0 and s["net_mxn"]>0 and r["max_drawdown_pct"]<=10)
    return dict(status="criterios exploratorios satisfechos; revision humana" if approved else "evidencia prospectiva insuficiente",
        approved=approved,days=round(closed_days,2),normal=r,stress=s)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--research",type=Path)
    p.add_argument("--forward",type=Path)
    p.add_argument("--out",type=Path,default=Path("resultados_v3"))
    p.add_argument("--self-test",action="store_true")
    a=p.parse_args()
    if a.self_test:
        suite=unittest.defaultTestLoader.loadTestsFromTestCase(TestV3)
        if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():raise SystemExit(1)
        return
    if a.research is None or a.forward is None: p.error("Se requieren archivos research y forward")
    raw=a.research.read_bytes(); current=a.forward.read_bytes()
    rows,locked=research(read_csv(raw))
    prospective=forward(read_csv(current),locked)
    result=dict(cutoff=iso(CUTOFF),research_sha256=hashlib.sha256(raw).hexdigest(),
        prospective_sha256=hashlib.sha256(current).hexdigest(),fee=FEE,friction=FRICTION,
        capital=INITIAL,max_order=LIMIT,planned_risk=RISK,candidates=rows,
        locked_candidate=locked["candidate"] if locked else None,prospective=prospective)
    a.out.mkdir(parents=True,exist_ok=True)
    (a.out/"resultados.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    lines=["# V3 — BTC/MXN investigación y paper trading","",
        "Histórico congelado hasta "+iso(CUTOFF)+"; histórico ya observado, no es prueba independiente de V3.",
        "Capital virtual 200 MXN; orden máxima 100 MXN; riesgo planificado 2 MXN, no garantizado.",
        "Comisión estimada 0.78% y fricción 0.15% por lado; estrés duplica fricción.",
        "Sin rellenar huecos; tendencia diaria, confirmación 4h, ATR, relación neta mínima 2:1.",
        "", "| Regla | ATR / R neto | Entrenamiento MXN / ops | Validación MXN / ops | Estrés MXN |",
        "|---|---:|---:|---:|---:|"]
    for r in rows:
        c=r["candidate"]; tr=r["train"]; va=r["validation"]; st=r["stress"]
        lines.append(f"| {c[0]} | {c[1]} / {c[2]} | {tr['net_mxn']:+.2f} / {tr['trades']} | {va['net_mxn']:+.2f} / {va['trades']} | {st['net_mxn']:+.2f} |")
    lines+=["",f"Candidato bloqueado: {result['locked_candidate'] or 'ninguno'}",
        f"Estado prospectivo: {prospective['status']}",
        "Umbral: 180 días, 50 operaciones no solapadas, límite Wilson 95% inferior de aciertos >=80%, rentabilidad neta y estrés positivos, drawdown <=10%.",
        "Wilson es descriptivo; las operaciones pueden depender entre sí. No demuestra 80% de probabilidad de rentabilidad de la inversión.",
        "Ninguna compra/venta real ni activación automática; exige revisión humana."]
    summary="\n".join(lines)+"\n"
    (a.out/"resumen.md").write_text(summary)
    print(summary)

class TestV3(unittest.TestCase):
    def test_aggregate_excludes_partial(self):
        b=[Bar(i*HOUR,100,102,98,101,1) for i in range(9)]
        self.assertEqual([x.t for x in aggregate(b,4)],[0,4*HOUR])
        self.assertEqual([x.t for x in aggregate(b[:2]+b[3:],4)],[4*HOUR])
    def test_wilson_not_win_rate(self):
        self.assertIsNone(wilson_lower(0,0))
        self.assertLess(wilson_lower(8,10),.8)
        self.assertLess(wilson_lower(10,10),.8)
        self.assertGreater(wilson_lower(50,50),.8)
    def test_stop_first_and_risk(self):
        b=[Bar(i*HOUR,100,101,99,100,1) for i in range(400)]
        b[2]=Bar(2*HOUR,100,115,90,100,1)
        r=run(b,{1:(True,False,2.)},0,len(b),CANDIDATES[0],0.)
        self.assertEqual(r["trades"],1)
        t=r["trade_log"][0]; self.assertEqual(t["reason"],"stop")
        self.assertLessEqual(t["cost"],100); self.assertLessEqual(t["planned_loss"],2.)
    def test_gap_blocks_entry(self):
        b=[Bar(i*HOUR,100,101,99,100,1) for i in range(420) if i!=100]
        self.assertEqual(run(b,{1:(True,False,2.)},0,len(b),CANDIDATES[0])["trades"],0)
    def test_no_candidate_no_forward(self):
        self.assertFalse(forward([],None)["approved"])
    def test_signals_no_future(self):
        b=[Bar(i*HOUR,100+i/100,101+i/100,99+i/100,100+i/100,1) for i in range(2000)]
        s=setup(b)
        self.assertEqual({i:v for i,v in s.items() if i<1600},setup(b[:1600]))

if __name__=="__main__":main()
