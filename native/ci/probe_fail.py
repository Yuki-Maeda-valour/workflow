"""確かめ専用(#569): 指定した回の Mac だけ失敗する。"""
import os, platform, sys
print('attempt', os.environ['GITHUB_RUN_ATTEMPT'], platform.system())
sys.exit(int(platform.system() == 'Darwin' and os.environ['GITHUB_RUN_ATTEMPT'] == sys.argv[1]))
