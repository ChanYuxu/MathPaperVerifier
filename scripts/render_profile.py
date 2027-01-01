"""Render a standalone profile of a stopped run. No model, no new judgment, no writes inside the run."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter, defaultdict
from html import escape
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure_pipeline import Store, load_json, measure, require, seconds, suspended, timeline
from mathpaperverifier.pipeline.controller import phase

STEPS = ("接稿冻结","清点与依赖图","定义与命题主干","证明与引文","综合检查与独审","验收","交付")
PHASES = {"initialization":"准备材料","formalization":"自主形式化","verification":"独立核验","delivery":"交付准备"}
LABELS = {"inventory":"清点数学项","graph_review":"复核原文依赖图","independent_inventory":"独立清点",
          "primary_draft":"主作者连续形式化","candidate_snapshot":"候选工程检查","literature":"历史文献与新颖性",
          "citation_sources":"收集引用文献","citations":"逐处应用与出处核对","citation_checks":"综合编译与依赖检查",
          "final_review/citation_sources":"出处终审","final_review/correspondence":"论文对照终审",
          "final_review/report":"整份报告终审","final_review/literature":"历史比较终审",
          "archive_precheck":"独立解压重建","proof_checks":"证明合并检查","proof_review":"证明复核汇总",
          "interface_checks":"主干编译检查","backtranslation":"反译","early_statement_review":"原文预审",
          "report_draft":"报告草稿","intake":"材料冻结","tex_preview":"TeX 预览"}
NUMBERS=("cached_input_tokens","uncached_input_tokens","output_tokens")


def span(value):
    if value is None:
        return "—"
    if 0 < value < 1:
        return "&lt;1 秒"
    h,rest=divmod(round(value),3600)
    m,s=divmod(rest,60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def count(value):
    return "—" if value is None else f"{value:,}"


def partition(records, windows, field):
    """Busy union and exclusively scheduled time. Never infer a causal speedup."""
    events=defaultdict(Counter)
    for row in records:
        begin,end=row["started"],row["ended"]
        require(end is not None and end>=begin,"A finished attempt needs a nonnegative observed interval.")
        events[begin][row[field]]+=1
        events[end][row[field]]-=1
    slots=defaultdict(lambda:{"busy":[],"alone":[]})
    running=Counter()
    for at in sorted(events):
        if running:
            for name in running:
                slots[name]["busy"].append((previous,at))
            if len(running)==1:
                slots[next(iter(running))]["alone"].append((previous,at))
        running+=events[at]
        previous=at
    return {name:{"busy":seconds(data["busy"],windows),"alone":seconds(data["alone"],windows)}
            for name,data in slots.items()}


def profile(run,priors=()):
    store=Store(run)
    stamp=store.event_summary()["sequence"]
    summary=measure(run,priors)
    require(not summary["active_at_end"], "For an active run open the live reader. Profile a stopped checkpoint.")
    clock=timeline(run)
    windows=suspended(store.events(kind="heartbeat"))
    rows=[]
    for a in store.accounting_attempts():
        owner=phase(a["job"],a["stage"])
        if summary["execution"]=="external" and a["job"]=="candidate_snapshot":
            owner="verification"
        rows.append({"job":a["job"],"step":str(a["stage"]),"phase":owner,"state":a["state"],
                     "started":a["started"],"ended":a["ended"]})
    require(stamp==store.event_summary()["sequence"]==summary["evidence_sequence"],
            "The evidence changed during analysis. Read a stopped checkpoint again.")
    require(rows and all(a["ended"] is not None for a in rows),"An unfinished attempt has no authoritative end time.")
    start,end=clock["from"],clock["through"]
    require(end>start and all(start<=a["started"]<=a["ended"]<=end for a in rows),
            "Attempt timestamps are outside the available clock history.")
    union=seconds([(a["started"],a["ended"]) for a in rows], windows)
    require(abs(union-summary["time"]["active_union_seconds"])<0.01,"Timing views disagree.")
    parts={field:partition(rows,windows,field) for field in ("step","phase","job")}
    for field,group in (("step","steps"),("phase","phases")):
        for key,record in summary[group].items():
            computed=parts[field].get(str(key),{}).get("busy",0)
            require(abs(computed-record["seconds"])<0.02,"Stage totals differ from the recorded interval union.")
    return summary,rows,parts,start,end


def esc(value):
    return escape(str(value),quote=True)


def trace(rows, start, end):
    bars=[]
    for a in rows:
        start_at,stop_at=a["started"]-start,a["ended"]-start
        label=esc(a["job"])+" · "+span(start_at)+" – "+span(stop_at)+" · "+esc(a["state"])
        bars.append(f'<i style="left:{100*start_at/(end-start):.5f}%;width:{100*(stop_at-start_at)/(end-start):.5f}%" title="{label}"></i>')
    return '<div class="track">'+"".join(bars)+'</div>'


def track_group(field,labels,rows,parts,start,end,metrics,jobs):
    out=[]
    for key,title in labels.items():
        batch=[a for a in rows if a[field]==key]
        ordered=sorted({a["job"] for a in batch},key=lambda k:-parts["job"].get(k,{}).get("busy",0))
        info=parts[field].get(key,{"busy":0,"alone":0})
        m=metrics.get(key,{})
        header=f'<span>{esc(title)}</span>{trace(batch,start,end)}<b>{span(info["busy"])}</b><em>{span(info["alone"])}</em>'
        if not batch:
            out.append(f'<div class="line absent">{header}</div>')
            continue
        body=[]
        for name in ordered:
            p=parts["job"].get(name,{"busy":0,"alone":0})
            item=jobs[name]
            label=esc(LABELS.get(name,name))
            if name in LABELS:
                label+='<small>'+esc(name)+'</small>'
            body.append(f'<tr><td>{label}</td><td>{item["attempts"]}</td><td>{span(p["busy"])}</td><td>{span(p["alone"])}</td>'
                        +''.join(f'<td>{count(item.get(col))}</td>' for col in NUMBERS)+'</tr>')
        sub=' · '.join(k+" "+count(m.get(v)) for k,v in zip(("缓存输入","未缓存输入","输出"),NUMBERS))
        out.append(f'<details><summary class="line">{header}</summary><div class="inset"><p>{sub}</p>'
                   '<div class="scroll"><table><thead><tr><th>任务</th><th>执行次数</th><th>占用时间</th><th>独占时间</th>'
                   '<th>缓存输入</th><th>未缓存输入</th><th>输出</th></tr></thead><tbody>'
                   +''.join(body)+'</tbody></table></div></div></details>')
    axis=''.join(f'<span>{span(x*(end-start)/4)}</span>' for x in range(5))
    return ('<div class="line labels"><span>展开任务</span><div class="axis">'+axis+'</div><b>占用时间</b><em>独占时间</em></div>'
            +''.join(out))


STYLE="""
:root{--ink:#152e43;--muted:#52677d;--border:#d7e0e7;--green:#067469;--line:#e6ecf2}
*{box-sizing:border-box}body{margin:0;background:#f4f7f9;color:var(--ink);font:15px/1.62 system-ui,-apple-system,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1190px;margin:auto;padding:36px 32px}header{padding-bottom:16px}
.brand{display:flex;justify-content:space-between;align-items:center;color:var(--green);font-size:13px;letter-spacing:.025em;font-weight:650;gap:9px;flex-wrap:wrap}
header p{overflow-wrap:anywhere}.mark{display:inline-block;height:15px;width:15px;vertical-align:-2px;border-radius:4px 4px 4px 0;background:linear-gradient(125deg,#123b57 50%,#12a293 50%)}
h1{font-size:clamp(22px,3vw,32px);line-height:1.25;letter-spacing:-.02em;margin:23px 0 10px}
h2{font-size:17px;margin:0 0 5px}small,.note,.labels,p,footer{color:var(--muted);font-size:13px}
small{display:block;font-size:12px}p{margin:5px 0 11px}header p{margin:0}
article,.tiles{border:1px solid var(--border);border-radius:14px;background:#fff;margin-bottom:15px;padding:20px 23px}
.tiles{display:grid;grid-template-columns:repeat(4,1fr);padding:0}
.tile{padding:17px 21px;border-right:1px solid var(--line)}.tile:last-child{border:0}
.tile strong{display:block;font-size:clamp(19px,2.1vw,27px);letter-spacing:-.02em;margin:3px 0}
.flag{background:#fff2d5;color:#854611;padding:5px 11px;border-radius:7px;letter-spacing:0}
.flag.released{background:#e2f3ee;color:#065b50}.line{display:grid;grid-template-columns:175px 1fr 94px 94px;gap:13px;align-items:center;border-top:1px solid var(--line);font-size:14px;padding:11px 0}
.line>span{font-weight:610}.labels{border:0;font-size:12px;padding-bottom:8px}
.axis{display:flex;justify-content:space-between;font-size:11px;font-weight:400}
.line b,.line em{text-align:right;font-style:normal;font-weight:500}.line em{color:var(--muted)}
summary{cursor:pointer;list-style:none}summary::-webkit-details-marker{display:none}summary:hover,summary:focus-visible{background:#f4f8fa}
summary span:before{display:inline-block;content:"›";color:var(--green);font-weight:700;margin-right:9px}
details[open] summary span:before{transform:rotate(90deg)}
.absent{color:#7a8797}.absent span{padding-left:14px}
.track{position:relative;height:15px;border-radius:4px;overflow:hidden;background:repeating-linear-gradient(90deg,#ebf1f5 0,#ebf1f5 calc(25% - 1px),#ccdbe5 calc(25% - 1px),#ccdbe5 25%)}
i{display:block;position:absolute;min-width:2px;height:100%;background:#087b70aa}
#steps i{background:#336399a6}.inset{padding:5px 13px 16px;border-radius:8px;background:#f6f9fa}
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:right;white-space:nowrap;border-bottom:1px solid var(--line);padding:8px 5px}
td:first-child,th:first-child{text-align:left;overflow-wrap:anywhere;white-space:normal;min-width:135px;max-width:315px}td:first-child{font-weight:500}
.dual{display:grid;grid-template-columns:1fr 1fr;gap:15px}.dual article{min-width:0}
.meter{display:grid;grid-template-columns:125px 1fr 83px;gap:12px;align-items:center;padding:6px 0;font-size:13px}
.meter span{overflow-wrap:anywhere}.meter b{text-align:right;font-weight:500}.meter .track{height:9px}
footer{overflow-wrap:anywhere;padding-bottom:16px}.id{font:12px ui-monospace,monospace}
@media(max-width:880px){main{padding:24px 16px}.tiles{grid-template-columns:1fr 1fr}.tile:nth-child(2){border-right:none}
.line{grid-template-columns:145px 1fr 75px 75px;gap:7px}.axis span:nth-child(even){display:none}.dual{display:block}}
@media(max-width:610px){.tile{padding:12px}.tile strong{font-size:20px}article{padding:14px}.line{grid-template-columns:minmax(0,1fr) 68px 68px;font-size:12px;gap:6px}
.line .track,.axis{grid-column:1/-1;grid-row:2}.labels{font-size:11px}.track{height:10px}
.axis span:nth-child(even){display:block}.axis{font-size:9px}.meter{grid-template-columns:112px 1fr 64px;gap:6px}.meter b{font-size:12px}}
@media print{main{padding:0}article,.tiles{break-inside:avoid}body{background:white}.track,i{print-color-adjust:exact}}
"""


def execution_evidence(summary):
    stats=summary.get("concurrency") or {}
    chain=summary.get("dependency_chain") or {}
    if not stats:
        return ""
    spans=stats["interval_seconds"]
    items="".join(f'<li><code>{esc(a["job"])}</code> · 执行 {span(a.get("worker_seconds"))}，就绪等待 '
                  f'{span(a.get("ready_wait_seconds"))}</li>' for a in chain.get("attempts",[]))
    return f"""<article id="concurrency"><h2>并行工作与依赖等待</h2>
<p>作者与审查并行 {span(spans["author_reader"])}　·　多位作者任务重叠 {span(spans["multiple_authors"])}　·　
已完成的证明合并任务 {count(len(stats["current_proof_merge_jobs"]))} 个</p>
<p>共观测到 {count(stats["observed_session_ids"])} 个不同模型会话，任务并发峰值 {count(stats["peak_observed_tasks"])}。
只合并有会话标识、起止时间齐全的任务区间，已剔除继承记录、合成任务和系统休眠。并发包含工具等待，不能据此计算提速倍数或独立证明数。</p>
<details><summary>账本中最长依赖链　{span(chain.get("seconds"))}</summary>
<p>按已记录的依赖与返工边计算，含就绪等待。输入可追溯的尝试为 {count(chain.get("bound_attempts"))} / {count(chain.get("observed_attempts"))}。未记录的因果关系会影响长度。</p>
<ol style="overflow-wrap:anywhere">{items}</ol></details></article>"""


def render(summary,rows,parts,start,end):
    times=summary["time"]
    compiler=summary["author_checks"]["observed"]
    usage=summary["usage"]
    recovery=times.get("recovery") or {}
    conn=summary["connections"]
    denominator=usage.get("input_tokens")
    cached=usage.get("cached_input_tokens")
    ratio=f"{cached/denominator:.1%}" if denominator and cached is not None else "未知"
    questions=summary["pending_literature_rows"]
    missing=usage.get("unreported_sessions")
    status="已有正式交付" if summary["delivery_available"] else "尚未交付"
    if questions:
        status+=f" · {questions} 项历史比较待核"
    release=" released" if summary["delivery_available"] else ""
    models=" / ".join(esc(k) for k in summary["requested_models"]) or "未记录模型"
    efforts=" / ".join(esc(k) for k in summary["requested_efforts"]) or "未记录推理档位"
    metric=[("经过时间",span(times.get("wall_seconds")),"含恢复间隔 "+span(recovery.get("between_seconds")) if recovery else "从启动到当前检查点"),
            ("任务运行时间",span(times.get("active_union_seconds")),"并发区间只计一次"),
            ("未缓存输入",count(usage.get("uncached_input_tokens")),"输入缓存占比 "+ratio),
            ("输出 Token",count(usage.get("output_tokens")),"用量未完整报告 "+count(missing)+" 次")]
    boxes="".join(f'<div class="tile"><small>{title}</small><strong>{value}</strong><small>{label}</small></div>'
                  for title,value,label in metric)
    by_step={str(k):v for k,v in summary["steps"].items()}
    phase_lines=track_group("phase",PHASES,rows,parts,start,end,summary["phases"],summary["by_job"])
    step_lines=track_group("step",{str(k):f"{k}　{n}" for k,n in enumerate(STEPS,1)},rows,parts,start,end,
                           by_step,summary["by_job"])
    owners=Counter(summary["rework"]["returns_by_target"])
    labels={"goals":"未闭合目标","instance":"类型类实例","tactic":"策略失败","name":"名称解析",
            "rewrite":"改写","limit":"资源限制","module":"模块导入","type":"类型不符",
            "syntax":"语法","cases":"分类讨论","other":"其他"}
    def meter(values):
        peak=max(values.values(),default=1) or 1
        return "".join(f'<div class="meter"><span>{esc(labels.get(key,key))}</span><div class="track">'
                       f'<i style="width:{n/peak*100:.3f}%"></i></div><b>{count(n)} 次</b></div>'
                       for key,n in sorted(values.items(),key=lambda p:-p[1])) or '<p>暂无记录</p>'
    grouped=Counter()
    for name,n in owners.items():
        key=name.split("/")[2].split(":")[0] if name.startswith("node/") and name.count("/")>=2 else name
        grouped[LABELS.get(key,{"proof":"证明作者","statement":"主干作者"}.get(key,key))]+=n
    failure_summary=meter(summary["author_checks"]["first_diagnostic_by_check"])
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>核验用时 · {esc(summary["name"])}</title><style>{STYLE}</style></head><body><main>
<header><div class="brand"><span><span class="mark"></span>　MathPaperVerifier　/　运行分析</span>
<span class="flag{release}">{status}</span></div>
<h1>时间和 Token 用在了哪里</h1>
<p>{esc(summary["name"])}　·　{models}　·　{efforts}　·　记录序号 {summary["evidence_sequence"]}</p></header>
<div class="tiles">{boxes}</div>
<article><h2>三阶段时间线</h2><p>同一时间轴上显示任务执行区间，颜色加深代表区间重叠。点击各行可查任务和实测用量。</p>
{phase_lines}<p>占用时间合并同组并发。独占时间仅统计没有其他组在运行的时段。展开后按单项任务计算，不能直接推算加速幅度。</p></article>
<article id="steps"><h2>七步核验</h2><p>这里按验收步骤统计同一批任务。早期形式化、独立复核、交付预检可以交错执行。两个视图的用时和 Token 不可相加。</p>
{step_lines}</article>
{execution_evidence(summary)}
<div class="dual"><article><h2>作者编译反馈</h2>
<p>实际执行 {count(compiler.get('executed'))} 次，通过 {count(compiler.get('passed'))} 次，失败 {count(compiler.get('failed'))} 次。每次失败按首条已定位诊断分类。</p>
{failure_summary}<p>缓存命中 {count(compiler.get("cache_hits"))} 次。独立重建与内核重放单独记录。</p></article>
<article><h2>返工去向</h2><p>控制器共发出 {sum(owners.values())} 次返工请求，按接手角色汇总。</p>{meter(grouped)}
<p>同一任务重新调度、连接重试和编译失败各自计数。</p></article></div>
<article><h2>模型启动与用量边界</h2>
<p>首个可见操作已记录 {count(conn.get("first_actions"))} / {count(conn.get("tracked"))} 个进程。
启动到首次响应的并发区间合并后为 {span(conn.get("awake_first_action_union_seconds"))}，包含初始化和模型思考。
记录到 {count(conn.get("observed_timeout_retries"))} 次客户端超时重试与 {count(conn.get("observed_https_fallbacks"))} 次 HTTPS 回退。该时段可能与其他工作重叠。</p>
<p>已报告输入 {count(denominator)}，其中缓存输入 {count(cached)}。缺失记录保留为未知，表中用 — 表示无可报告数据。页面仅统计已观测用量，不推算费用。时间轴按经过时间定位，占用统计扣除已观测的机器休眠。</p></article>
<footer>执行状态 {esc(summary['state'])} · 结论 {esc(summary['status'])} · 人工审查 {esc(summary['human_review'] or '未记录')}。
本页用于运行分析，数学结论以该版本的核验证据为准。<br><span class="id">request　{esc(summary["request_sha256"])}<br>
controller　{esc(summary["controller_sha256"])}</span></footer></main></body></html>"""


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    parser.add_argument("--prior",type=Path,action="append",default=[])
    parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args()
    target=args.output.resolve()
    require(not target.is_relative_to(args.run.resolve()) and
            not any(target.is_relative_to(p.resolve()) for p in args.prior),
            "Select a new path outside the run and its earlier checkpoints.")
    text=render(*profile(args.run.resolve(strict=True),args.prior))
    with target.open("x",encoding="utf-8") as output:
        output.write(text)
    print(target)


if __name__=="__main__":
    main()
