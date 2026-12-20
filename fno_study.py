src = open("study.py").read()
calls = open("fno_calls.txt").read().strip()
start = src.index('CALLS = """'); end = src.index('"""', start + 11) + 3
src = src[:start] + 'CALLS = """' + calls + '"""' + src[end:]
src = src.replace("study/raw.json.gz", "study/raw_fno.json.gz")
exec(compile(src, "study.py", "exec"))
