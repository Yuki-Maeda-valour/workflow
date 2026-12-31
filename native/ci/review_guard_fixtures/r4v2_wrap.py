"""R4V-2(#591)の、旧版への差し込みの地点。共通の入口 `wrap.py` が読む。R4V-2 の担当が、ここにだけ足す。

- 地点は `evidence`(対象は、読む根拠のパス)・`compare`・`final_bytes`・`attest:today`。
- `compare` が不一致を返した行も控える。例外の無い回の記録(`R4V_WRAP_TRACE`)の `line` に、その行を書く。9 か所の不一致は
  出力が同じなので、狙いの所で落ちたことを、この行で確かめる。
"""
import json
import os
import sys


def install(context):
    names, through = context['namespace'], context['through']
    legacy, main = names['__file__'], sys.modules['__main__']
    returned = []

    def watch(frame, event, _):
        if frame.f_code.co_name != 'compare' or frame.f_code.co_filename != legacy:
            return None

        def inside(frame, event, value):
            if event == 'return' and value is False:
                returned.append(frame.f_lineno)
            return inside
        return inside

    def compared(*args):
        previous = sys.gettrace()
        sys.settrace(watch)
        try:
            return compare(*args)
        finally:
            sys.settrace(previous)

    def path_of(args, *_):
        return os.path.join(os.getcwd(), args.evidence) if args.evidence else None

    def site(name, function, subject=lambda *_: None):
        def wrapper(*args):
            return through(name, subject(*args), function, args, {})
        wrapper.__name__ = name
        return wrapper

    compare = names['compare']
    names['compare'] = site('compare', compared)
    names['evidence'] = site('evidence', names['evidence'], path_of)
    names['final_bytes'] = site('final_bytes', names['final_bytes'])
    datetime = names['datetime']

    class Date:
        @staticmethod
        def today():
            return through('attest:today', None, datetime.date.today, (), {})

    class Datetime:
        date = Date
    names['datetime'] = Datetime
    trace = main.trace

    def traced(error):
        trace(error)
        path = os.environ.get('R4V_WRAP_TRACE')
        if error is None and returned and path:
            with open(path, encoding='utf-8') as handle:
                record = json.load(handle)
            record.update(line=returned[-1], function='compare')
            with open(path, 'w', encoding='utf-8') as handle:
                json.dump(record, handle)
    main.trace = traced
