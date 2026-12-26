"""Bygger en .mq5 til et C++-program som kjører EA-en på 1m-data: python build.py EA.mq5 ut [--timer]"""
import re, subprocess, sys, os
src, out = sys.argv[1:3]
here = os.path.dirname(os.path.abspath(__file__))
s = open(src, encoding='utf-8-sig').read().replace('\r', '')
s = re.sub(r'^#(property|include).*$', '', s, flags=re.M)
s = re.sub(r'^input group.*$', '', s, flags=re.M)
s = re.sub(r'^input\s+(\w+)\s+(\w+)\s*=\s*([^;]+);', r'\1 \2 = \3; static Reg reg_\2("\2", &\2);', s, flags=re.M)
s = s.replace('long ids[];', 'std::vector<long> ids;').replace('MqlRates r[];', 'std::vector<MqlRates> r;')
if '--timer' in sys.argv:  # originalen: hopp over chart-teksten
    s = re.sub(r'^void DrawInfo\(\)\n\{.*?^\}', 'void DrawInfo() {}', s, flags=re.M | re.S)
fn = re.compile(r'^((?:int|void|bool|double|string)\s+\w+\([^;{}]*?\))\s*(?=\{)', re.M)
protos = ';\n'.join(m.group(1) for m in fn.finditer(s)) + ';\n'
i = fn.search(s).start()
cpp = f'#include "{here}/mql.hpp"\n' + s[:i] + protos + s[i:] + f'\n#include "{here}/main.hpp"\n'
open(out + '.cpp', 'w').write(cpp)
sys.exit(subprocess.call(['g++', '-std=c++17', '-O2', '-w', out + '.cpp', '-o', out] + (['-DTIMER_EA'] if '--timer' in sys.argv else [])))
