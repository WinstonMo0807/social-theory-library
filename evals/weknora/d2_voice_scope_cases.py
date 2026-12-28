"""Unpublished fictional contrasts. No passages, names, or questions from the shelf."""
from itertools import product


def cases():
    # The question concerns exactly the marked thesis, never a book or a real person.
    topics = [
        ("群体边界未必以地域隔离为前提", "群体边界的形成是否一定要求空间分隔"),
        ("职业分类掩盖了家庭内部的分工", "怎样理解职业统计的分析单位及其局限"),
        ("互惠义务只在一定关系中成立", "互惠义务具有什么样的适用范围"),
        ("仪式秩序可以容纳对权威的异议", "仪式秩序与公开异议之间是什么关系"),
    ]
    for i, (swap, kind) in enumerate(product(range(2),range(8))):
        actor,other = (("顾映舟","陶思弦") if not swap else ("陶思弦","顾映舟"))
        thesis, question = topics[(kind+swap)%len(topics)]
        text, expected = [
            (f"研究者{actor}指出，{thesis}。", actor),
            (f"学者{actor}向{other}说：“{thesis}。”", actor),
            (f"学者{actor}主张{thesis}，但学者{other}反对这一说法。", actor),
            (f"学者{actor}认为解释过于宽泛；学者{other}认为{thesis}。", other),
            (f"{thesis}。",""),
            (f"在{other}的材料中，{thesis}。",""),
            (f"受访者回答：“{thesis}。”",""),
            (f"学者{actor}没有说过{thesis}。",""),
        ][kind]
        yield dict(n=i,kind=kind,text=text,expected=expected,thesis=thesis,question=question+"？")
