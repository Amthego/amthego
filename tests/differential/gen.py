"""Corpus du test differentiel des lecteurs d'arguments et de montants
(red team 2026-12-22). Usage : gen.py DOSSIER GRAINE NOMBRE.
Ecrit args.jsonl (corps), amounts.jsonl (paires de montants)."""
import json
import random
import struct
import sys

out_dir, seed, count = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
random.seed(seed)
hand = [
 '{"a":1}', '{"a":1.0}', '{"a":1e0}', '{"a":10e-1}', '{"a":-0}', '{"a":-0.0}', '{"a":0e5}',
 '{"a":9007199254740992}', '{"a":9007199254740993}', '{"a":-9007199254740993}', '{"a":9007199254740992.0}',
 '{"a":9007199254740993.0}', '{"a":9.007199254740993e15}', '{"a":1e16}', '{"a":1e21}', '{"a":1e22}', '{"a":1e308}',
 '{"a":1e309}', '{"a":-1e309}', '{"a":1e-400}', '{"a":5e-324}', '{"a":2.5e-324}', '{"a":4.9e-324}',
 '{"a":123456789012345678901234567890}', '{"a":0.1}', '{"a":0.30000000000000004}', '{"a":1.7976931348623157e308}',
 '{"a":1E2}', '{"a":1e+2}', '{"a":100000000000000000000}', '{"a":1e20}', '{"a":123e-20}', '{"a":0.000001}', '{"a":0.0000001}',
 '{"a":01}', '{"a":+1}', '{"a":.5}', '{"a":5.}', '{"a":0x10}', '{"a":NaN}', '{"a":Infinity}', '{"a":-Infinity}',
 '{"a":1,"a":2}', '{"a":1,"\\u0061":2}', '{"a":{"b":1,"b":1}}', '[{"a":1,"a":1}]', '{"a\\u0000":1,"a":2}',
 '{"\\ud800":1}', '{"a":"\\ud800"}', '{"a":"\\udc00\\ud800"}', '{"a":"\\ud83d\\ude00"}', '{"a":"😀"}',
 '{"\\ud83d\\ude00":1,"\\uff61":2,"\\u00e9":3,"e":4}', '{"\\uffff":1,"\\ud800\\udc00":2}',
 '{"a":"\\u2028\\u2029"}', '{"a":"\\u007f\\u0080\\u009f"}', '{"a":"\\u0000\\u001f\\b\\f\\n\\r\\t"}', '{"a":"/\\/"}',
 '{"a":"e\\u0301"}', '{"a":"\\u00e9"}', '{"e\\u0301":1,"\\u00e9":2}',
 '{"a":true}', '{"a":false}', '{"a":null}', '{"a":TRUE}', '{"a":nul}', '[]', '{}', '"x"', '1', 'null', 'true', '1.5',
 ' {"a":1} ', '{"a":1}\n', '{"a":1} x', '{"a":1}{"b":2}', '', ' ', '\ufeff{"a":1}', '{"a":[1,]}', '{"a":1,}', "{'a':1}",
 '{"a":"\\x41"}', '{"a":"\\u00"}', '{"a":"tab\there"}', '{"a":"nl\nhere"}', '{"a" : [ 1 , 2 ] }', '{\n"a":1\r\n}',
 '{"$serde_json::private::RawValue":"1"}', '{"__proto__":1}', '{"__proto__":{"x":1},"y":2}', '{"constructor":1}',
 '[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[[1]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]]',
 '[' * 5000 + ']' * 5000,
 '{"a":-9007199254740992}', '{"a":-9007199254740991.5}', '{"a":4503599627370496.5}', '{"a":4503599627370497}',
 '{"a":1.0000000000000002}', '{"a":0.1e1}', '{"a":100e-2}', '{"a":12345678901234567890e-10}',
 '{"amount":80,"order_id":42}', '{"order_id":42,"amount":80.00}',
]
def rstr():
    pool = ['a','b','é','e\u0301','😀','\uff61','\u0000','\u001f','"','\\','/','\u2028','\u007f','\ud7ff','\ue000','\ufffd','z','A',' ']
    return ''.join(random.choice(pool) for _ in range(random.randint(0,6)))
def rnum():
    c = random.random()
    if c < .25: return random.randint(-2**53, 2**53)
    if c < .35: return random.choice([2**53, 2**53+1, -2**53-1, 0, -0.0, 1e21, 1e-7, 5e-324, 1.7976931348623157e308])
    if c < .7: return random.uniform(-1e6, 1e6)
    e = random.randint(-30, 30)
    return random.random() * 10**e * random.choice([1,-1])
def rval(d=0):
    c = random.random()
    if d > 4 or c < .3: return rnum()
    if c < .5: return rstr()
    if c < .6: return random.choice([True, False, None])
    if c < .8: return [rval(d+1) for _ in range(random.randint(0,4))]
    return {rstr(): rval(d+1) for _ in range(random.randint(0,4))}
def render_num(x):
    if isinstance(x, int):
        return random.choice([str(x), str(x)+'.0', f'{x}e0'] if abs(x) < 10**15 else [str(x)])
    return random.choice([repr(x), f'{x:.17g}', f'{x:e}', f'{x:.20e}'])
def render(v):
    if isinstance(v, bool) or v is None: return json.dumps(v)
    if isinstance(v, (int, float)): return render_num(v)
    if isinstance(v, str): return json.dumps(v, ensure_ascii=random.random() < .5)
    if isinstance(v, list): return '[' + ','.join(render(x) for x in v) + ']'
    return '{' + ','.join(json.dumps(k, ensure_ascii=random.random()<.5) + ':' + render(x) for k, x in v.items()) + '}'


def ties(n):
    """Nombres a egalite entre deux ecritures les plus courtes, et doubles quelconques."""
    out = []
    while len(out) < n:
        k = random.random()
        if k < 0.4:
            f = random.randint(1, 2**53) * random.choice([1, -1]) + random.choice([0.25, 0.75, 0.5, 0.125, 0.375])
            s = repr(f)
        elif k < 0.7:
            s = repr(struct.unpack("d", struct.pack("Q", random.getrandbits(64)))[0])
            if "n" in s:
                continue
        else:
            s = f"{random.randint(1, 10**17)}e{random.randint(-330, 300)}"
        out.append('{"x":%s}' % s)
    return out


AMOUNT_HAND = ["80", "80.0", "080", "8e1", "8E+1", "800e-1", " 80", "80 ", "\t80", "80\n", "+80", "-80", "-0", "0",
               ".8e2", "80.", "0x50", "1e400", "1e-400", "NaN", "Infinity", "\u0668\u0660", "\uff18\uff10", "8_0",
               "80\u00a0", "\u00a080", "\u200b80", "\u300080", "\x0b80", "\x0c80", "1,000", "80e", "--80", "", "8 0",
               "1e401", "1e-401", "12345678901234567890123", "12345678901234567890123.0", "0.1", ".1", "1e2", "100"]


def amount():
    k = random.random()
    if k < 0.3:
        return random.choice(AMOUNT_HAND)
    digits = "".join(random.choice("0123456789") for _ in range(random.randint(0, 6)))
    s = random.choice(["", "+", "-"]) + digits
    if random.random() < 0.5:
        s += "." + "".join(random.choice("0123456789") for _ in range(random.randint(0, 4)))
    if random.random() < 0.3:
        s += random.choice("eE") + random.choice(["", "+", "-"]) + str(random.randint(0, 410))
    if random.random() < 0.1:
        s = random.choice([" ", "\t", "\u00a0", "\n"]) + s
    return s


cases = list(hand) + [render(rval()) for _ in range(count)] + ties(count)
with open(f"{out_dir}/args.jsonl", "w") as f:
    for c in cases:
        f.write(json.dumps(c) + "\n")
pairs = [(a, b) for a in AMOUNT_HAND for b in AMOUNT_HAND] + [(amount(), amount()) for _ in range(count // 4)]
with open(f"{out_dir}/amounts.jsonl", "w") as f:
    for p in pairs:
        f.write(json.dumps(p) + "\n")
print(f"{len(cases)} corps, {len(pairs)} paires de montants")
