"""Linux の CI で review-agent のジョブの中身の時間を測る(使い捨て)。引数: <platform> <実行物>"""
import sys; from pathlib import Path
sys.path[:0] = ['native/ci']
import build, check_workflow
check_workflow.R4X4_TIMEOUTS['review-agent'] = 85
build.review_agent_prepare(sys.argv[1]); build.review_agent_probe(Path(sys.argv[2]).resolve(), linux=True)
