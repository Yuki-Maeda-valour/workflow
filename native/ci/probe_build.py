"""確かめ専用(#569): build の検査と比較を省き、2 回のビルドと tar だけを作る。"""
import sys
import build
name, work = sys.argv[1], build.workspace()
stage = build.reproduce(name, work)
build.pack_tar(stage, work / (name + '.tar'), [*build.BUILD_FILES, 'record.json'])
