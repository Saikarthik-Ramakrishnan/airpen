# Apply plan.json to the deck: slide transitions (Morph with a fade fallback, or fade through black)
# and automatic entrance builds (they start by themselves after the transition, one step after another).
import sys, re, json, zipfile, os

src, plan_path, dst = sys.argv[1], sys.argv[2], sys.argv[3]
plan = json.load(open(plan_path))

MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
P14 = "http://schemas.microsoft.com/office/powerpoint/2010/main"
P159 = "http://schemas.microsoft.com/office/powerpoint/2015/09/main"


def transition_xml(t):
    if t["type"] == "fadeBlack":
        return '<p:transition spd="slow"><p:fade thruBlk="1"/></p:transition>'
    if t["type"] == "morph":
        return (f'<mc:AlternateContent xmlns:mc="{MC}"><mc:Choice xmlns:p159="{P159}" Requires="p159">'
                f'<p:transition xmlns:p14="{P14}" spd="slow" p14:dur="{int(t.get("dur", 1000))}"><p159:morph option="byObject"/></p:transition>'
                f'</mc:Choice><mc:Fallback><p:transition spd="med"><p:fade/></p:transition></mc:Fallback></mc:AlternateContent>')
    raise ValueError(t)


class Ids:
    def __init__(self, start): self.n = start
    def __call__(self):
        self.n += 1
        return self.n


def tgt(spid): return f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl>'


def anim(ids, spid, attr, frm, to, dur):
    v = lambda x: f'<p:fltVal val="{x}"/>' if isinstance(x, (int, float)) else f'<p:strVal val="{x}"/>'
    return (f'<p:anim calcmode="lin" valueType="num"><p:cBhvr additive="base"><p:cTn id="{ids()}" dur="{dur}" fill="hold"/>{tgt(spid)}'
            f'<p:attrNameLst><p:attrName>{attr}</p:attrName></p:attrNameLst></p:cBhvr>'
            f'<p:tavLst><p:tav tm="0"><p:val>{v(frm)}</p:val></p:tav><p:tav tm="100000"><p:val>{v(to)}</p:val></p:tav></p:tavLst></p:anim>')


def effect(ids, spid, fx, dur, delay, node, has_text):
    preset = {"fade": (10, 0), "float": (42, 0), "zoom": (53, 16), "wipeLeft": (22, 8), "wipeUp": (22, 4)}[fx]
    cid = ids()
    grp = ' grpId="0"' if has_text else ""
    beh = [f'<p:set><p:cBhvr><p:cTn id="{ids()}" dur="1" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst></p:cTn>{tgt(spid)}'
           f'<p:attrNameLst><p:attrName>style.visibility</p:attrName></p:attrNameLst></p:cBhvr><p:to><p:strVal val="visible"/></p:to></p:set>']
    fade = lambda: f'<p:animEffect transition="in" filter="fade"><p:cBhvr><p:cTn id="{ids()}" dur="{dur}"/>{tgt(spid)}</p:cBhvr></p:animEffect>'
    if fx == "fade":
        beh.append(fade())
    elif fx == "float":                      # fade in while rising a short distance
        beh.append(fade())
        beh.append(anim(ids, spid, "ppt_x", "#ppt_x", "#ppt_x", dur))
        beh.append(anim(ids, spid, "ppt_y", "#ppt_y+.04", "#ppt_y", dur))
    elif fx == "zoom":                       # grow from the centre while fading in
        beh.append(anim(ids, spid, "ppt_w", 0, "#ppt_w", dur))
        beh.append(anim(ids, spid, "ppt_h", 0, "#ppt_h", dur))
        beh.append(fade())
    elif fx in ("wipeLeft", "wipeUp"):       # LibreOffice's PowerPoint table: wipe(left) = from the left, wipe(down) = from the bottom
        f = "wipe(left)" if fx == "wipeLeft" else "wipe(down)"
        beh.append(f'<p:animEffect transition="in" filter="{f}"><p:cBhvr><p:cTn id="{ids()}" dur="{dur}"/>{tgt(spid)}</p:cBhvr></p:animEffect>')
    return (f'<p:par><p:cTn id="{cid}" presetID="{preset[0]}" presetClass="entr" presetSubtype="{preset[1]}" fill="hold"{grp} nodeType="{node}">'
            f'<p:stCondLst><p:cond delay="{int(delay)}"/></p:stCondLst><p:childTnLst>{"".join(beh)}</p:childTnLst></p:cTn></p:par>')


def timing_xml(builds, shapes):
    ids = Ids(2)                             # 1 = root, 2 = main sequence
    steps, t, text_ids = [], 0, []
    for step in builds:
        effs, first, end = [], True, 0
        for e in step:
            for name in e["names"]:
                if name not in shapes:
                    raise KeyError(f"no shape named {name!r}")
                spid, has_text = shapes[name]
                effs.append(effect(ids, spid, e["fx"], e["dur"], e.get("delay", 0), "afterEffect" if first else "withEffect", has_text))
                first = False
                if has_text and spid not in text_ids:
                    text_ids.append(spid)
            end = max(end, e.get("delay", 0) + e["dur"])
        steps.append(f'<p:par><p:cTn id="{ids()}" fill="hold"><p:stCondLst><p:cond delay="{int(t)}"/></p:stCondLst><p:childTnLst>{"".join(effs)}</p:childTnLst></p:cTn></p:par>')
        t += end
    group = (f'<p:par><p:cTn id="{ids()}" fill="hold"><p:stCondLst><p:cond delay="indefinite"/>'
             f'<p:cond evt="onBegin" delay="0"><p:tn val="2"/></p:cond></p:stCondLst><p:childTnLst>{"".join(steps)}</p:childTnLst></p:cTn></p:par>')
    bld = "".join(f'<p:bldP spid="{i}" grpId="0" animBg="1"/>' for i in text_ids)
    return ('<p:timing><p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot"><p:childTnLst>'
            '<p:seq concurrent="1" nextAc="seek"><p:cTn id="2" dur="indefinite" nodeType="mainSeq"><p:childTnLst>'
            f'{group}</p:childTnLst></p:cTn>'
            '<p:prevCondLst><p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst>'
            '<p:nextCondLst><p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst>'
            '</p:seq></p:childTnLst></p:cTn></p:par></p:tnLst>'
            f'{"<p:bldLst>" + bld + "</p:bldLst>" if bld else ""}</p:timing>'), t


def shape_index(xml):
    out, dup = {}, set()
    for m in re.finditer(r'<p:(sp|pic)>(.*?)</p:\1>', xml, re.S):
        c = re.search(r'<p:cNvPr id="(\d+)" name="([^"]*)"', m.group(2))
        if not c:
            continue
        name = c.group(2)
        if name in out:
            dup.add(name)
        out[name] = (c.group(1), "<a:t>" in m.group(2))
    return out, dup


zin = zipfile.ZipFile(src)
order = sorted([n for n in zin.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)], key=lambda n: int(re.findall(r"\d+", n)[0]))
assert len(order) == len(plan["slides"]), (len(order), len(plan["slides"]))
new = {}
for i, name in enumerate(order):
    x = zin.read(name).decode("utf-8")
    sp = plan["slides"][i]
    shapes, dup = shape_index(x)
    animated = {n for st in sp["builds"] for e in st for n in e["names"]}
    morphing = {n for n in shapes if n.startswith("!!")}
    if dup & (animated | morphing):
        raise SystemExit(f"slide {i+1}: duplicate names {dup & (animated | morphing)}")
    add = transition_xml(sp["transition"])
    total = 0
    if sp["builds"]:
        tim, total = timing_xml(sp["builds"], shapes)
        add += tim
    assert "<p:transition" not in x and "</p:clrMapOvr>" in x
    new[name] = x.replace("</p:clrMapOvr>", "</p:clrMapOvr>" + add, 1).encode("utf-8")
    print(f"slide {i+1}: {sp['transition']['type']:9s} builds {sum(len(e['names']) for st in sp['builds'] for e in st):3d} effects, {total/1000:.1f} s")
tmp = dst + ".tmp"
with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
    for item in zin.infolist():
        zout.writestr(item, new.get(item.filename, zin.read(item.filename)))
os.replace(tmp, dst)
print("wrote", dst)
