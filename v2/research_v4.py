"""Frozen BTC/MXN pattern study; no private APIs, orders or live trading."""
import argparse, csv, json, math, hashlib, statistics, unittest
from pathlib import Path
from datetime import datetime, timezone
from backtest import Bar, read_csv, window, contiguous_segments, ema, iso, HOUR
from backtest_v3 import aggregate, wilson_lower

CUT=1798833600 # 2027-01-01 20:00 UTC, fixed historical snapshot
# New independent observation begins after design date, not at an earlier price.
FORWARD=int(datetime.fromisoformat("2027-01-02T02:00:00+00:00").timestamp())
INITIAL, LIMIT, RESERVE, RISK=200.,100.,100.,2.
FEE, SLIP=.0078,.0015
REGIMES=("alcista","lateral","bajista")
PATTERNS=("ruptura","rebote")
RULES=[(r,p,h) for r in REGIMES for p in PATTERNS for h in (48,96,168)]

def features(bars):
    """Features at closed four-hour intervals, using only closed past daily bars."""
    result={}
    for a,b in contiguous_segments(bars):
        seg=bars[a:b]; f=aggregate(seg,4); d=aggregate(seg,24)
        if len(f)<21 or len(d)<20: continue
        de=ema([x.c for x in d],20)
        fe=ema([x.c for x in f],20)
        idx={x.t:a+i for i,x in enumerate(seg)}
        j=-1
        for i in range(20,len(f)):
            x=f[i]; close=x.t+4*HOUR
            while j+1<len(d) and d[j+1].t+24*HOUR<=close:j+=1
            if j<19:continue
            slope=de[j]/de[j-5]-1
            regime="alcista" if d[j].c>de[j] and slope>.005 else "bajista" if d[j].c<de[j] and slope<-.005 else "lateral"
            prev=f[i-1]; past=f[i-12:i]
            br=x.c>max(y.h for y in past) and x.v>=statistics.mean(y.v for y in f[i-20:i])
            rb=x.l<=min(y.l for y in past)*1.01 and x.c>prev.c and x.c>x.o
            atr=statistics.mean(max(f[k].h-f[k].l,abs(f[k].h-f[k-1].c),abs(f[k].l-f[k-1].c)) for k in range(i-13,i+1))
            result[idx[close-HOUR]]=(regime,br,rb,atr)
    return result

def plan(x,atr,cash,slip):
    entry=x.o*(1+slip); dist=max(1.5*atr,.015*entry)
    if not 0<dist<=.05*entry:return None
    stop=entry-dist; unit=entry*(1+FEE)
    loss=unit-stop*(1-slip)*(1-FEE)
    target=(unit+2*loss)/((1-slip)*(1-FEE))
    if target>entry*1.12:return None
    budget=min(LIMIT,max(0,cash-RESERVE),RISK*unit/loss)
    qty=math.floor(budget/unit*1e8)/1e8
    if budget<10 or qty<=0:return None
    return entry,stop,target,qty,qty*unit,qty*loss

def hold_counterfactual(bars,i,j,k,end,segment_end,slip):
    # Fixed horizon buy/hold after costs; illustrative, not a trade outcome.
    if k>=min(end,segment_end[j]) or bars[j].t-bars[i].t!=HOUR:return None
    return round(100*(bars[k].o*(1-slip)*(1-FEE)/(bars[j].o*(1+slip)*(1+FEE))-1),4)

def test_rule(bars,feat,start,end,rule,slip=SLIP,audit=None,period=""):
    regime,pattern,h=rule; cash=INITIAL; trades=[]; blocked_until=-1; peak=INITIAL; dd=0.
    # A planned horizon never spans a data gap; no overlap even after early exit.
    segment_end={}
    for a,b in contiguous_segments(bars):
        for i in range(a,b):segment_end[i]=b
    for i in sorted(feat):
        if not start<=i+1<end:continue
        r,br,rb,atr=feat[i]; j=i+1; k=j+h
        reason=None
        if r!=regime or not (br if pattern=="ruptura" else rb):reason="condicion no coincide"
        elif j<blocked_until:reason="ventana ya reservada"
        elif k>=min(end,segment_end[j]) or bars[j].t-bars[i].t!=HOUR:reason="horizonte incompleto o hueco"
        else:
            trade=plan(bars[j],atr,cash,slip)
            if trade is None:reason="filtro de coste, riesgo o capital"
        if reason:
            if audit is not None and (br or rb):audit.append([period,*rule,iso(bars[i].t+HOUR),r,reason,hold_counterfactual(bars,i,j,k,end,segment_end,slip)])
            continue
        entry,stop,target,qty,cost,planned=trade
        # Cash and mark-to-liquidation equity during the position, including costs.
        before=cash; cash-=cost
        for q in range(j,k+1):
            x=bars[q]; raw=None
            if x.o<=stop:raw=x.o
            elif q==k:raw=x.o
            elif x.l<=stop:raw=stop
            elif x.h>=target:raw=target
            if raw is not None:
                net=qty*raw*(1-slip)*(1-FEE); cash+=net
                peak=max(peak,cash); dd=max(dd,(peak-cash)/peak)
                trades.append(dict(entry_utc=iso(bars[j].t),exit_utc=iso(x.t),cost=cost,planned_loss=planned,pnl=net-cost,stop=stop,target=target))
                break
            equity=cash+qty*x.c*(1-slip)*(1-FEE); peak=max(peak,equity); dd=max(dd,(peak-equity)/peak)
        blocked_until=k+1
    n=len(trades); w=sum(t["pnl"]>0 for t in trades); l=wilson_lower(w,n)
    return dict(trades=n,wins=w,win_pct=round(100*w/n,2) if n else None,
        wilson95_lower_pct=round(100*l,2) if l is not None else None,
        net_mxn=round(cash-INITIAL,4),max_drawdown_pct=round(100*dd,3),trade_log=trades)

def benchmark(bars,start,end):
    if end<=start:return None
    qty=math.floor(LIMIT/(bars[start].o*(1+SLIP)*(1+FEE))*1e8)/1e8
    cost=qty*bars[start].o*(1+SLIP)*(1+FEE)
    value=qty*bars[end-1].c*(1-SLIP)*(1-FEE)
    cash=INITIAL-cost; peak=INITIAL; dd=0.
    for x in bars[start:end]:
        equity=cash+qty*x.c*(1-SLIP)*(1-FEE); peak=max(peak,equity); dd=max(dd,(peak-equity)/peak)
    return dict(net_mxn=round(value-cost,4),max_drawdown_pct=round(dd*100,3))

def study(bars,forward_bars):
    b,start=window(bars,datetime.fromtimestamp(CUT,timezone.utc),365,True)
    split_t=b[start].t+int(365*24*.7)*HOUR
    split=next(i for i,x in enumerate(b) if x.t>=split_t)
    f=features(b); audit=[]; rows=[]
    for rule in RULES:
        tr=test_rule(b,f,start,split,rule,audit=audit,period="entrenamiento")
        va=test_rule(b,f,split,len(b),rule,audit=audit,period="validacion_historica")
        stress=test_rule(b,f,split,len(b),rule,SLIP*2)
        rows.append(dict(rule=list(rule),train=tr,validation=va,stress=stress))
    # Pick on training only. Historical validation has already been viewed
    # in earlier versions; no claim of independent V4 evidence.
    qualified=[x for x in rows if x["train"]["trades"]>=20 and x["train"]["net_mxn"]>0
               and (x["train"]["wilson95_lower_pct"] or 0)>=80 and x["train"]["max_drawdown_pct"]<=10]
    selected=max(qualified,key=lambda x:x["train"]["net_mxn"]) if qualified else None
    locked=selected if selected and selected["validation"]["trades"]>=10 and selected["validation"]["net_mxn"]>0 and selected["stress"]["net_mxn"]>0 else None
    # All fixed rules remain shadow observations; cannot promote based on them.
    prospective={"status":"sin datos nuevos suficientes","approved":False,"shadow":[]}
    if forward_bars and any(x.t==FORWARD for x in forward_bars) and forward_bars[0].t<=FORWARD-20*24*HOUR:
        end=len(forward_bars); st=next(i for i,x in enumerate(forward_bars) if x.t>=FORWARD)
        days=(forward_bars[-1].t+HOUR-FORWARD)/86400
        missing=int(days*24)-(end-st)
        if 0<=missing<=min(24,.005*days*24):
            ff=features(forward_bars); shadow=[]
            for r in RULES:
                normal=test_rule(forward_bars,ff,st,end,r,audit=audit,period="prospectivo")
                stress=test_rule(forward_bars,ff,st,end,r,SLIP*2)
                shadow.append(dict(rule=list(r),normal=normal,stress=stress))
            prospective=dict(status="observacion prospectiva sin activar entradas",approved=False,days=round(days,2),shadow=shadow)
            if locked:
                x=next(s for s in shadow if s["rule"]==locked["rule"]); n=x["normal"]
                prospective["approved"]=bool(days>=180 and n["trades"]>=50 and (n["wilson95_lower_pct"] or 0)>=80 and n["net_mxn"]>0 and x["stress"]["net_mxn"]>0 and n["max_drawdown_pct"]<=10)
    return dict(rows=rows,locked=locked["rule"] if locked else None,prospective=prospective,
        benchmark_train=benchmark(b,start,split),benchmark_validation=benchmark(b,split,len(b)),
        train_start=iso(b[start].t),validation_start=iso(b[split].t),end=iso(CUT),forward_start=iso(FORWARD),
        observed=len(b),signals=len(f)),audit

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--research",type=Path);p.add_argument("--forward",type=Path);p.add_argument("--out",type=Path,default=Path("resultados_v4"));p.add_argument("--self-test",action="store_true");a=p.parse_args()
    if a.self_test:
        if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests)).wasSuccessful():raise SystemExit(1)
        return
    if not a.research or not a.forward:p.error("Requiere archivos research y forward")
    raw=a.research.read_bytes(); current=a.forward.read_bytes()
    result,audit=study(read_csv(raw),read_csv(current));result["research_sha256"]=hashlib.sha256(raw).hexdigest()
    result["forward_sha256"]=hashlib.sha256(current).hexdigest()
    a.out.mkdir(parents=True,exist_ok=True)
    (a.out/"resultados.json").write_text(json.dumps(result,indent=2,allow_nan=False))
    with (a.out/"descartadas.csv").open("w",newline="") as file:
        w=csv.writer(file);w.writerow(["periodo","regla_regimen","patron","horizonte_h","senal_utc","regimen_actual","motivo","retorno_hold_neto_pct"]);w.writerows(audit)
    lines=["# V4 BTC/MXN — investigación estadística","",
        f"Velas observadas: {result['observed']}; reglas fijas: {len(RULES)}; cierres 4h con indicadores: {result['signals']}.",
        "Capital 200 MXN, maximo 100 por orden, riesgo planificado 2 MXN no garantizado; coste 0.78% y friccion 0.15% por lado.",
        "Historico exploratorio ya observado; sin interpolar. Etiquetas de 2, 4 o 7 dias, sin solapamiento por regla.",
        f"Comprar y mantener (100 MXN mas reserva): entrenamiento {result['benchmark_train']['net_mxn']:+.2f} MXN; validacion {result['benchmark_validation']['net_mxn']:+.2f} MXN.",
        "","| Regimen/patron | Dias | Entr. neto / n | Valid. neto / n | Acierto valid. |","|---|---:|---:|---:|---:|"]
    for x in result["rows"]:
        r,p,h=x["rule"];tr=x["train"];v=x["validation"]
        lines.append(f"| {r}/{p} | {h//24} | {tr['net_mxn']:+.2f} / {tr['trades']} | {v['net_mxn']:+.2f} / {v['trades']} | {v['win_pct'] if v['win_pct'] is not None else 'n/d'} |")
    lines.extend(["",f"Candidato bloqueado: {result['locked'] or 'ninguno'}",f"Estado: {result['prospective']['status']}",f"Registros de descarte: {len(audit)} (por regla; no equivalen a oportunidades unicas); retorno hipotetico de compra/mantenimiento si horizonte observado.","Exigir 180 dias, 50 operaciones no solapadas, limite Wilson inferior >=80%, neto y estres positivos; no garantiza rentabilidad futura. Sin avisos ni ordenes reales."])
    report="\n".join(lines)+"\n";(a.out/"resumen.md").write_text(report);print(report)

class Tests(unittest.TestCase):
    def test_reglas(self):self.assertEqual(len(set(RULES)),18)
    def test_plan_limits(self):
        x=Bar(0,100,101,99,100,1);p=plan(x,2,200,SLIP)
        self.assertIsNotNone(p);self.assertLessEqual(p[4],100);self.assertLessEqual(p[5],2)
        self.assertIsNone(plan(x,20,200,SLIP))
    def test_gap_no_trade(self):
        b=[Bar(i*HOUR,100,102,98,100,1) for i in range(400) if i!=20]
        self.assertEqual(test_rule(b,{1:("alcista",True,False,2)},0,len(b),("alcista","ruptura",48))["trades"],0)
    def test_nonoverlap_and_stop(self):
        b=[Bar(i*HOUR,100,105,90,100,1) for i in range(200)]
        f={i:("alcista",True,False,2) for i in range(1,10)}
        r=test_rule(b,f,0,len(b),("alcista","ruptura",48));self.assertEqual(r["trades"],1);self.assertLess(r["net_mxn"],0)
    def test_counterfactual_missing(self):
        b=[Bar(i*HOUR,100,100,100,100,1) for i in range(60)]
        self.assertIsNone(hold_counterfactual(b,0,1,49,60,{1:20},SLIP))
        self.assertLess(hold_counterfactual(b,0,1,49,60,{1:60},SLIP),0)
    def test_no_false_confidence(self):
        self.assertLess(wilson_lower(8,10),.8)
    def test_benchmark_flat_costs(self):
        b=[Bar(i*HOUR,100,100,100,100,1) for i in range(2)]
        self.assertLess(benchmark(b,0,2)["net_mxn"],0)

if __name__=="__main__":main()
