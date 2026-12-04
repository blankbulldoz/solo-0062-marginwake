import argparse
from pathlib import Path

from . import demo
from .errors import Problem
from .http import listen
from .service import Service


def main():
    parser = argparse.ArgumentParser(description='裕刻发布准入工作台')
    parser.add_argument('--db', type=Path, default=Path('.marginwake/marginwake.sqlite'), help='工作区 SQLite 路径')
    parser.add_argument('--port', type=int, default=8736, help='本机 HTTP 端口')
    parser.add_argument('--demo', action='store_true', help='导入内置的合成样例')
    parser.add_argument('--reservation-story', action='store_true',
                        help='在临时库与本机端口复演预算预占完整故事（含并发交错）')
    parser.add_argument('--check', help='运行指定的生产工作流核验')
    args = parser.parse_args()
    try:
        if args.check:
            from .verification import run
            run(args.check)
            return
        if args.reservation_story:
            from .reservation_story import play
            from .verification import endpoint
            with endpoint() as call:
                play(call, emit=print)
            return
        if not 0 <= args.port <= 65535:
            raise Problem('端口超出范围')
        service = Service(args.db)
        if args.demo:
            demo.load(service)
        with listen(service, args.port) as server:
            print(f'裕刻工作台 · http://127.0.0.1:{server.server_port}', flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return
    except (Problem, OSError) as exc:
        parser.exit(1, f'{exc}\n')


if __name__ == '__main__':
    main()
