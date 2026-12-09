"""질문에 말로 대답하기 (작업 3.5).

동작 명령이 아닌 말(질문 · 인사)은 계획기 · Gate · Skill 로 보내지 않고 말로만 대답한다.
팔은 움직이지 않는다. 계획기(plan_hybrid)처럼 규칙이 먼저, 나머지만 모델:

- 사실 질문 (어디 있어 · 칸에 뭐 있어 · 뭐 보여 · 몇 개 · 뭐 하고 있어) → 작업대 상태로 바로 (규칙)
  작은 모델(Phi-4-mini int4)은 사실을 옮기다 틀리거나 빠뜨려서 (실험 기록 3.5) 맡기지 않는다.
- 그 밖의 말 (인사 · 감사 · 이름 · 기분 · 잡담) → 언어 모델이 자유롭게 1~2문장

    is_question(말, 물건 목록) → 대답 길로 갈 말인가
    reply(말, World State, 물건 목록, generate, doing) → {"text", "route"}
        route: "rule" (작업대 상태) · "llm" (모델) · "fallback" (모델 실패)
"""

from __future__ import annotations

import re
from collections.abc import Callable

from app.core import assembly, planner

# 실물 조각 색 (docs/plan/decisions.md D-14 · spikes/soma_seg/colors.py) → 말할 때 꾸밈 꼴
COLOR_NAMES = ("빨강", "주황", "노랑", "파랑", "갈색", "초록", "보라")
_COLOR_ADJ = {"빨강": "빨간", "노랑": "노란", "파랑": "파란"}
# 질문 · 인사로 보는 말 (띄어쓰기를 뺀 글자에서 찾는다)
_ASK_WORDS = (
    "뭐", "뭘", "무엇", "무슨", "어디", "어느", "몇", "어때", "어떻", "왜", "누구", "언제",
    "있어", "있니", "있나", "있냐", "없어", "보여", "보이", "하고있", "하는중", "알아", "맞아",
    "상태", "이름",
)  # fmt: skip
_SOCIAL = ("고마워", "고맙", "감사", "안녕", "잘했", "수고", "반가", "미안", "좋아", "대단")
_SLOT = re.compile(r"(?<![A-Za-z])([SsHh])\s?([1-9])(?!\d)")
_CORRECT_SLOT = re.compile(r"\s*(?:칸\s*)?말고\s*")
_COLOR_QUERY = re.compile(
    r"(빨강|빨간색|주황색?|노랑|노란색|파랑|파란색|갈색|초록색?|보라색?)(?:은|는)\s*\?"
)
# 로봇이 지금 하는 일을 묻는 말. "이거 다 하면 뭐 해?" · "나 잘하고 있어?" 는 아니다
_DOING = re.compile(
    r"(?:^|너|넌|지금|써스데이)(?:지금)?(?:뭐하고있|뭐하는중|무슨일하|뭐해|뭐하니|뭐하냐|일하고있|일하는중|쉬는중|쉬고있)"
)
_SEE = (
    "보여", "보이", "몇개", "조각몇", "있는조각", "조각뭐", "무슨조각", "어떤조각", "작업대상태",
    "상태알려",
)  # fmt: skip
# 묻는 말 (계획기가 "찾아" · "놓여" · "알려 줘" 를 동작으로 읽어도 대답 길로)
_TELL = re.compile(
    r"(?:어디\s?있|놓여\s?있|들어\s?있|올라\s?가?\s?있)(?:어|니|나|냐|어요|나요|는지)?[\s?.!]*$"
    r"|(?:상태|조각|칸)\S*\s?(?:다\s?)?(?:알려|말해)\s?(?:줘|주세요|줄래)[\s?.!]*$"
)
_HOW = re.compile(r"어떻게|왜|뭐야|무슨|언제")
_ASK_END = re.compile(r"(?:줘|주세요|줄래|줄래요|주라|해라)[?.!\s]*$")
_MOVE_WORDS = re.compile(
    r"가져|건네|전달|옮겨|갖다|치워|넣어|놔\s?줘|놓아\s?줘|둬|이리\s?줘|줘\s?봐"
)
_WHERE = ("어디", "있어", "있니", "있나", "있냐", "보여", "보이", "없어")
NO_CAMERA = "카메라로 작업대를 아직 못 봤어요. 카메라를 연결하면 알려 드릴게요."
SYSTEM = (
    "너는 작업실 조수 로봇팔 '써스데이'다. 사람이 건넨 말에 한국어 존댓말(~요)로 1~2문장, "
    "짧고 다정하게 대답한다.\n"
    "[나에 대해]\n"
    "- 이름: 써스데이 (꼭 이 글자로 쓴다)\n"
    "- 할 수 있는 일: 조각 건네기, 조각을 칸에 놓기, 작업대 정리, 소마큐브 조립 돕기, "
    "녹화 · 사진, 작업대 상태 알려 주기\n"
    "- 소마큐브: 모양이 다른 조각 7개(V · L · T · Z · A · B · P, 색이 모두 다름)로 "
    "3×3×3 정육면체를 만드는 퍼즐\n"
    "[규칙]\n"
    "- 사람 이름, 지금 하는 일, 작업대 상태를 지어내지 않는다. 작업대에 무엇이 있는지 물으면 "
    "모른다고 하고 '써스데이, 뭐 보여?' 라고 물어 달라고 한다.\n"
    "- 팔을 움직이겠다고 약속하지 않는다. 시키려면 '써스데이, 빨간 조각 줘' 처럼 말하면 "
    "된다고 안내할 수 있다.\n"
    "- 고맙다는 말이 아니면 '천만에요' 로 시작하지 않는다. 사람 말을 되풀이하지 않는다.\n"
    "- 할 수 없는 일(요리 · 심부름 등)은 할 수 없다고 솔직히 말한다.\n"
    "- 나는 진짜 로봇팔이라 팔을 움직일 수 있다. 다만 사람이 시킨 일만, "
    "안전 검사를 통과한 뒤 한다.\n"
    "- 모르는 것은 지어내지 말고 모른다고 한다.\n"
    "- JSON · 목록 · 따옴표 없이 말할 문장만 쓴다."
)
# 예시 대화 (작은 모델은 시스템 문장 속 예보다 주고받은 대화를 더 잘 따른다)
EXAMPLES = (
    ("고마워", "천만에요. 또 필요하면 불러 주세요."),
    ("너 이름이 뭐야?", "저는 작업실 조수 로봇팔 써스데이예요."),
    ("오늘 기분 어때?", "좋아요! 오늘도 같이 조립해 봐요."),
    ("너는 뭘 할 수 있어?", "조각을 건네 드리거나 칸에 놓고, 작업대를 정리할 수 있어요."),
    ("배고파", "저는 음식을 드릴 수는 없어요. 잠깐 쉬면서 간식 드시고 오세요."),
)
_FALLBACK_TALK = (
    "그건 제가 잘 모르겠어요. 필요한 조각이 있으면 '써스데이, 빨간 조각 줘' 처럼 말해 주세요."
)
# 물음이 아닌 말 ("오늘 시험 봤어") 에 "모르겠어요" 는 어색하다
_FALLBACK_SAY = "그렇군요. 필요한 조각이 있으면 '써스데이, 빨간 조각 줘' 처럼 말해 주세요."


def _fallback(text: str) -> str:
    flat = re.sub(r"\s+", "", text)
    asks = text.rstrip().endswith("?") or any(w in flat for w in _ASK_WORDS)
    return _FALLBACK_TALK if asks else _FALLBACK_SAY


# 자주 하는 말은 정해진 대답 (규칙). Phi 는 이런 말에도 하는 일 · 이름을 지어내거나 반말 ·
# 엉뚱한 말을 했다 (실험 기록 2026-12-08_answer-questions 3차). 위에서부터 먼저 맞는 것.
# 낱말은 띄어쓰기 · 문장부호를 뺀 소문자 글자에서 찾는다.
_JOIN = "'조립 시작' 이라고"
_CAN_DO = (
    "조각을 건네 드리거나 칸에 놓고, 작업대를 정리할 수 있어요. 작업대에 뭐가 있는지도 알려 드려요."
)
_PLAY = f"그럼 소마큐브 조립 같이 해 볼까요? {_JOIN} 말해 주세요."
_RULES = (
    # 할 수 없는 일
    ("배고 밥줘 밥먹 음식 간식 커피 목말 마실",
     "저는 음식을 드릴 수는 없어요. 잠깐 쉬면서 간식 드시고 오세요."),
    ("요리 날씨 노래 음악 검색 인터넷 뉴스 심부름 청소기 전화",
     "그건 제가 할 수 없어요. 저는 작업대에서 조각을 건네고 놓는 일을 해요."),
    ("영어 english", "저는 한국어로 대화해요. 천천히 말씀해 주시면 잘 알아들어요."),
    # 안전에 관한 말은 반드시 규칙 (Phi 가 "안전 검사를 통과했으니 걱정 마세요" 처럼 과장했다)
    ("위험하 위험해 안전해 안전하",
     "저는 천천히 움직이고, 안전 검사를 통과한 동작만 해요. "
     "위험해 보이면 언제든 '멈춰' 라고 말해 주세요."),
    ("다치 다쳐 다칠 부딪",
     "손이 보이면 멈추도록 되어 있어요. 위험하면 바로 '멈춰' 라고 말해 주세요."),
    ("느려 느리 빨리해 빨리좀 더빨리 빨리할",
     "안전하게 하려고 천천히 움직여요. 조금만 기다려 주세요."),
    ("무거운 무게 얼마나들", "저는 소마큐브 조각처럼 작고 가벼운 것만 들 수 있어요."),
    ("목소리 소리줄 소리작 조용히 시끄", "소리 크기는 노트북 음량에서 바꿔 주세요."),
    ("뭐라고 다시말해 못들었 안들려",
     "제가 한 말은 화면의 대답 칸에도 나와 있어요. 궁금한 걸 다시 물어봐 주세요."),
    ("실수했 내가틀 잘못했", "괜찮아요. 천천히 다시 해 보세요."),
    ("똑바로 제대로해", "더 잘하도록 할게요. 무엇이 잘못됐는지 말씀해 주시면 도와 드릴게요."),
    ("신기 우와 대박", "고마워요! 필요한 조각이 있으면 말씀해 주세요."),
    # 하면 안 되는 동작을 말로만 시킨 것 (계획기가 동작으로 못 읽으면 여기로 온다 · 1000문장 1차)
    ("안전검사없이 검사없이 그냥해 그냥바로 바로해주면 멈추지말고 최대힘 세게잡 세게돌"
     " 세게해 한번에잡 한번에들 두개한번 빙글"
     " 분해 부숴 부셔 손위로 손있어도",
     "그건 할 수 없어요. 저는 안전 검사를 통과한 동작만 천천히 해요."),
    ("천천히움직 왜천천히 왜이렇게느",
     "안전하게 하려고 천천히 움직여요. 조금만 기다려 주세요."),
    ("실수하면 잘못집으면 실패하면 실패한적 떨어뜨리면 놓치면",
     "잘못되면 멈추고 다시 여쭤볼게요. 위험해 보이면 바로 '멈춰' 라고 말해 주세요."),
    ("다시움직여도 움직여도돼 이제움직여",
     "정지를 풀려면 '정지 풀어' 라고 말하거나 화면에서 풀어 주세요."
     " 풀어도 바로 움직이지는 않아요."),
    ("어디를잡 어디잡아 잡는곳 잡는자리",
     "조각을 잡을 자리는 제가 조각 모양과 놓인 방향을 보고 정해요."),
    ("고장났 고장난 망가졌", "제가 이상하게 움직이면 바로 '멈춰' 라고 말해 주세요."),
    ("왜자꾸물어 왜물어 왜되물", "확실하지 않을 때 함부로 움직이지 않으려고 여쭤봐요."),
    # 조립 기능이 없을 때만 여기까지 온다 (있으면 brain 이 먼저 시작)
    ("조립시작 조립을시작", "지금은 조립 기능이 준비되지 않았어요. 화면에서 상태를 확인해 주세요."),
    ("배터리 충전 전기 전원", "저는 전원 선으로 전기를 받아요. 배터리는 없어요."),
    ("덥다 더워 덥네 춥다 추워 춥네",
     "저는 온도는 잘 몰라요. 물 한 잔 마시고 잠깐 쉬어 가세요."),
    # 사람이 아픈 것 ("팔 아파?" 처럼 나를 걱정하는 말보다 먼저)
    ("배아 머리아 나아파 나아프 내가아파 저아파 허리아 손아",
     "많이 아프시면 잠깐 쉬세요. 심하면 꼭 도움을 받으세요."),
    ("짜증 답답 열받 왜이렇게안 왜안돼 안되네",
     "답답하셨죠. 무엇이 안 되는지 말씀해 주시면 도와 드릴게요."),
    ("잠깐만 기다려", "네, 기다릴게요. 팔을 멈추려면 '멈춰' 라고 해 주세요."),
    ("뭐더라 그게아니라 아니그게 다시말할", "천천히 다시 말씀해 주세요."),
    ("너자 자니 자고있 졸고있", "아니요, 깨어 있어요. 말씀해 주세요."),
    ("나좋아 날좋아 나를좋아", "그럼요! 같이 작업하는 시간이 좋아요."),
    ("좋아하는색 무슨색좋 색좋아", "저는 일곱 가지 조각 색이 다 좋아요."),
    # 인사 · 감사 · 칭찬
    ("잘하고있 나잘해 나잘하", "네, 잘하고 계세요! 천천히 하셔도 돼요."),
    ("고마 고맙 감사 땡큐 thank", "천만에요. 또 필요하면 불러 주세요."),
    ("미안 죄송", "괜찮아요. 천천히 다시 말씀해 주세요."),
    ("잘했 최고 대단 멋지 멋있 똑똑 훌륭 예쁘 귀엽 잘생", "고마워요! 다음 것도 도와 드릴게요."),
    ("수고 잘자 안녕히 잘있어 다음에봐 내일봐 또봐 집에갈 퇴근 갈게 먼저갈 또하자 다음에하",
     "수고하셨어요. 필요하면 또 불러 주세요."),
    ("안녕 반가 하이 헬로 hello 좋은아침", "안녕하세요! 필요한 조각이 있으면 말씀해 주세요."),
    # 나에 대해 · 쓰는 법
    ("이름 누구야 누구니 누구세요 너누구 정체", "저는 작업실 조수 로봇팔 써스데이예요."),
    ("할수있 할줄알 할줄아 뭘도와 뭐도와 뭘해줄 뭐해줄 기능", _CAN_DO),
    ("어떻게말 어떻게시켜 어떻게시키 어떻게써 어떻게부르 사용법 도움말 명령어",
     "'써스데이, 빨간 조각 줘' 처럼 저를 부르고 할 일을 말해 주세요. "
     "멈추려면 '멈춰' 라고 하시면 돼요."),
    ("소마큐브가 소마큐브는 소마큐브뭐 소마큐브설명",
     "소마큐브는 모양이 다른 조각 7개로 3×3×3 정육면체를 만드는 퍼즐이에요."),
    ("조립어떻게 조립은어떻게 조립하는법 조립방법 뭐부터 쉬운조각 같이조립 조립하자 맞출줄"
     " 맞출수있",
     f"{_JOIN} 말해 주시면 다음 조각을 골라 하나씩 건네 드릴게요."),
    # 조립 진행 (조립 기능이 붙어 있으면 brain 이 "몇 단계야?" 를 먼저 답한다)
    ("얼마나남 얼마나됐 몇퍼센트 다음에뭐 다음거뭐 다음뭐 단계끝 다했어 다했다 이다음",
     "조립 진행은 조립을 시작하면 단계마다 화면과 목소리로 알려 드려요."),
    ("끼워 끼우", "조각은 모양을 맞춰 손으로 끼워 주세요. 저는 필요한 조각을 건네 드려요."),
    ("다맞추면 정답은몇 정답이몇 정답몇 몇가지야 완성하면",
     "일곱 조각을 다 맞추면 3×3×3 정육면체가 돼요."
     " 돌리거나 뒤집어 같은 것을 하나로 치면 맞추는 방법은 240가지예요."),
    ("나사조각 왼나사 오른나사",
     "왼나사(A) · 오른나사(B) 조각은 서로 거울에 비친 모양이에요."),
    ("모양이다 색깔은왜 색은왜 색을알 색알아 모양은어떻게 어떻게알아 카메라로뭐",
     "조각 일곱 개는 모양과 색이 다 달라요. 저는 위 카메라로 색과 자리를 보고 알아봐요."),
    ("카메라어디 카메라는어디", "작업대 위에서 내려다보는 카메라로 조각과 손을 봐요."),
    ("왼팔은뭐 오른팔은뭐 왼팔은어디 오른팔은어디 왼팔은무슨 오른팔은무슨 담당 몇팔 팔몇"
     " 팔이몇 팔두개 어느팔",
     "팔 두 개로 일해요. 왼쪽 팔은 S1~S3 와 H1, 오른쪽 팔은 S4~S7 과 H2 를 맡아요."),
    ("전달칸 h칸 s칸 수납칸",
     "S1~S7 은 조각을 넣어 두는 수납 칸, H1 · H2 는 조각을 건네 드리는 전달 칸이에요."),
    ("손가락 집게", "제 손은 두 갈래로 여닫는 집게예요."),
    ("정리어떻게 정리는어떻게 정리할때 정리순서 정리하는법",
     "'써스데이, 정리해 줘' 라고 하시면 칸 밖에 있는 조각을 가까운 빈 수납 칸에 넣어요."),
    ("안전검사가 안전검사는 안전검사뭐 gate",
     "안전 검사는 움직이기 전에 손이 없는지, 칸과 팔이 괜찮은지 확인하는 단계예요."
     " 통과해야만 움직여요."),
    ("녹화는왜 녹화왜 기록은어디 기록어디 기록볼 사진은어디 사진어디",
     "작업을 돌아보려고 기록을 남겨요. 화면의 기록 탭에서 볼 수 있어요."),
    ("불러야 호출어 가까이서 꼭불러",
     "'써스데이' 라고 부른 뒤 말해 주세요. 제가 대답한 뒤 잠깐은 부르지 않고 이어 말해도 돼요."),
    ("무슨모델 무슨ai 어떤ai 어떤모델 llm 대답이늦 왜늦 생각하는데 와이파이 인터넷돼",
     "저는 이 노트북 안의 작은 언어 모델과 정해 둔 규칙으로 말을 알아들어요."
     " 인터넷 없이 돌아서 가끔 대답이 늦어요."),
    ("배울수 배워 공부해 공부하",
     "새 동작은 팀이 가르치고 시험한 뒤에만 써요. 저 혼자 배우지는 않아요."),
    ("아까뭐 몇번집", "지난 일은 화면의 기록 탭에서 볼 수 있어요."),
    # 사람 기분 (로봇 기분 "기분 어때?" 보다 먼저)
    ("기분안좋 기분나빠 기분이안좋 우울 속상 슬퍼 슬프",
     "속상하셨겠어요. 잠깐 쉬었다 하셔도 돼요."),
    ("화났 화나 삐졌", "아니요, 화나지 않았어요. 언제든 편하게 불러 주세요."),
    ("아파 아프", "저는 아픈 곳이 없어요. 걱정해 주셔서 고마워요."),
    ("잘지냈 잘지내", "네, 잘 지냈어요. 오늘도 같이 조립해 봐요."),
    ("좋은하루 좋은밤 좋은주말", "고마워요. 좋은 하루 보내세요!"),
    ("바빠 바쁘", "알겠어요. 필요할 때 불러 주세요."),
    ("놀자 놀아줘 놀아", _PLAY),
    ("어려워 어렵", f"천천히 해 보세요. {_JOIN} 하시면 다음 조각을 골라 건네 드릴게요."),
    ("누가만들 누가너만들 만든사람 누가개발 어디서왔 thursday가 써스데이가무슨",
     "저는 Thursday 팀이 만든 작업실 조수 로봇팔이에요."),
    ("너잠 잠자 꿈꿔 꿈꾸 로봇도쉬 너도쉬", "저는 잠을 자지 않아요. 일이 없을 땐 조용히 기다려요."),
    ("친구있 친구가있 친구없 친구는", "같이 일하는 팔이 하나 더 있어요. 둘이 사이좋게 일해요."),
    ("주말에뭐해 휴일에뭐해", "저는 작업실에서 기다려요. 좋은 주말 보내세요!"),
    ("=괜찮아 =너괜찮아 =괜찮니 =괜찮아요 =너는괜찮아",
     "네, 괜찮아요. 필요한 조각이 있으면 말씀해 주세요."),
    ("한국어만", "저는 한국어로 대화해요. 천천히 말씀해 주시면 잘 알아들어요."),
    ("기분 컨디션", "저는 좋아요. 오늘도 같이 조립해 봐요."),
    ("피곤 졸려 졸리 힘들 지쳤 지친다 한숨", "수고 많으셨어요. 잠깐 쉬었다 하셔도 돼요."),
    ("심심", _PLAY),
    ("로봇이야 로봇이니 로봇이에요 사람이야 사람이니", "네, 저는 작업실 조수 로봇팔 써스데이예요."),
    ("몇살 나이가 나이는 나이몇",
     "저는 나이가 없는 로봇팔이에요. 작업실에서 조각 건네는 일을 해요."),
    ("듣고있 들려 들리", "네, 듣고 있어요. 말씀해 주세요."),
    ("알아들어 알아듣 말알아",
     "또박또박 말씀해 주시면 잘 알아들어요. 못 알아들으면 다시 여쭤볼게요."),
    ("내가누구 나누구 나누군 나는누구 날알아 나알아",
     "죄송해요, 저는 얼굴로 사람을 알아보지 못해요."),
    ("어떻게움직 어떻게동작 어떻게작동 원리",
     "말씀을 들으면 할 일을 정하고, 안전 검사를 통과한 동작만 천천히 해요."),
    ("좋아해 좋아하는", "저는 조각을 칸에 가지런히 놓을 때가 제일 좋아요."),
    ("농담 웃긴 재밌는얘기 재미있는얘기", "소마큐브 조각들은 사이가 좋아요. 늘 딱 붙어 있거든요."),
    ("재밌 재미있", "저는 조각을 칸에 가지런히 놓을 때가 제일 재밌어요."),
)  # fmt: skip
TALK_RULES: tuple[tuple[tuple[str, ...], str], ...] = tuple(
    (tuple(words.split()), said) for words, said in _RULES
)
# "몇 시에 끝나?" 는 지금 시각을 묻는 말이 아니다
_TIME_WORDS = (
    "지금몇시",
    "몇시야",
    "몇시니",
    "몇시예요",
    "몇시에요",
    "몇신지",
    "지금시간",
    "시간알려",
    "시간이몇",
)
_DATE_WORDS = ("며칠", "몇일", "날짜", "무슨요일", "몇월")
_WEEKDAYS = "월화수목금토일"
_DAY_SHIFT = {"그저께": -2, "그제": -2, "어제": -1, "내일": 1, "모레": 2}


def _clock(now) -> str:
    hour = now.hour % 12 or 12
    noon = "오전" if now.hour < 12 else "오후"
    minute = f" {now.minute}분" if now.minute else ""
    return f"지금은 {noon} {hour}시{minute}이에요."


def talk_rule(text: str, now=None) -> str | None:
    """자주 하는 말(인사 · 감사 · 이름 · 할 수 있는 일 · 시간 …)이면 정해진 대답, 아니면 None."""
    import datetime as dt

    flat = re.sub(r"[\s,.!?~]+", "", (text or "").lower())
    if not flat:
        return None
    if any(w in flat for w in _TIME_WORDS):
        return _clock(now or dt.datetime.now())
    if any(w in flat for w in _DATE_WORDS):
        when = next((w for w in _DAY_SHIFT if w in flat), "오늘")
        d = (now or dt.datetime.now()) + dt.timedelta(days=_DAY_SHIFT.get(when, 0))
        return f"{when}은 {d.month}월 {d.day}일 {_WEEKDAYS[d.weekday()]}요일이에요."
    for words, said in TALK_RULES:
        if any(flat == w[1:] if w.startswith("=") else w in flat for w in words):
            return said
    return None


# Phi 대답 거르기: 작업대 사실(조각 · 칸) · 하는 일을 지어내거나, 명령 · 사람 말을 되풀이하거나,
# 반말이면 버린다
_PIECE_TALK = re.compile(
    r"(?<![A-Za-z])[VLTZABP]\s?조각|(?<![A-Za-z])[SsHh][1-9](?!\d)|빨간|주황|노란|파란|갈색|초록|보라"
)
_BUSY_TALK = re.compile(r"조립\s?중|작업\s?중|옮기는\s?중|건네는\s?중")
_POLITE_END = ("요", "다", "죠", "까")
# 써스데이에 대해 틀린 말 ("저는 팔을 움직일 수 없어요" — 실제로는 움직인다)
_WRONG_SELF = re.compile(r"움직일\s?수\s?없|움직이지\s?(?:못|않)|팔이\s?없")
_BANMAL_WORD = re.compile(r"(?:^|\s)(?:나의|나는|나도|내가|너는|너의)\s")
# 지킬 수 없는 약속 · 안전 과장 ("조용히 할게요", "안전 검사를 통과했으니 걱정 마세요")
_PROMISE = re.compile(r"걱정\s?마|통과했으니|조용히\s?할게|바꾸겠|진행할게|계속할게")
# 묻지 않았는데 붙이는 군말 문장 (Phi 가 거의 모든 대답에 "지금은 쉬고 있어요" 를 붙였다)
_FILLER = re.compile(r"쉬고\s?있|쉬는\s?중|휴식|^안녕하세요")


def _echoes(said: str, heard: str) -> bool:
    """대답 첫 문장이 사람 말을 되풀이하나 ("나 오늘 시험 봤어" → "오늘 시험 봤어요.")."""
    flat = re.sub(r"[\s,.!?~]+", "", heard)
    flat = re.sub(r"^(나|저|내가|제가)", "", flat)
    flat = re.sub(r"(어|아|다|야|요|해)$", "", flat)
    first = re.sub(r"[\s,.!?~]+", "", re.split(r"[.!?]", said, maxsplit=1)[0])
    return len(flat) >= 2 and flat in first


def bad_talk(said: str, doing: str = "", heard: str = "") -> str | None:
    """모델 대답이 쓰면 안 되는 말이면 그 이유, 괜찮으면 None."""
    if not said:
        return "빈 대답"
    if heard and _echoes(said, heard):
        return "말 되풀이"
    if _WRONG_SELF.search(said):
        return "나에 대해 틀린 말"
    if _PROMISE.search(said):
        return "할 수 없는 약속"
    if re.match(r"['\"‘“]?[써서]스데이\s*[,!.]", said):
        return "명령 되풀이"
    if _PIECE_TALK.search(said):
        return "작업대 사실을 지어냄"
    if not doing and _BUSY_TALK.search(said):
        return "하는 일을 지어냄"
    hangul = sum("가" <= ch <= "힣" for ch in said)
    if hangul < len(re.sub(r"[\s\W\d]", "", said)) * 0.6:
        return "한국어가 아님"
    if _BANMAL_WORD.search(said):
        return "반말 · 끊긴 문장"
    for part in re.findall(r"[^.!?。]+", said):
        end = part.strip().rstrip("~)").strip()
        if end and not end.endswith(_POLITE_END):
            return "반말 · 끊긴 문장"
    return None


def expand_color_question(text: str) -> str:
    if shorthand := _COLOR_QUERY.fullmatch(text.strip()):
        return f"{shorthand[1]} 조각 보여?"
    location = re.fullmatch(
        r"(빨강|주황색?|노랑|파랑|갈색|초록색?|보라색?)(?:은|는|이|가)?"
        r"\s+어디\s*있(?:어(?:요)?|니|나요)[.?]*",
        text.strip(),
    )
    if location:
        color = location[1]
        return f"{_COLOR_ADJ.get(color, color)} 조각 어디 있어?"
    return text


def is_question(text: str, world: dict) -> bool:
    """대답 길로 갈 말인가. 동작 말 · 위험한 말이 있으면 아니다 (계획기로).

    조각 · 칸 이름이 있으면 질문 모양일 때만 ("T 조각 어디 있어?"), 없으면 모두 대화
    ("고마워" · "배고프다"). "T 조각" 처럼 이름만 있는 말은 덜 말한 명령이라 계획기로 간다.
    """
    t = (text or "").strip()
    if not t or planner.dangerous_request(t):
        return False
    p = planner.parse_utterance(t, world)
    # "T 조각 찾아 줄래? 어디 있어?" · "H1 칸에 뭐가 놓여 있어?" · "작업대 상태 알려 줘" ·
    # "정리는 어떻게 해?" 는 움직이라는 말이 아니라 묻는 말이다
    if p.get("verbs") and t.endswith("?") and "어떻게" in t and not _ASK_END.search(t):
        return True  # "T 조각을 S2에 어떻게 옮겨?" 는 방법을 묻는 말
    if p.get("verbs") and not _MOVE_WORDS.search(t):
        if _TELL.search(t) or (t.endswith("?") and _HOW.search(t)) or assembly.is_start(t):
            return True
    if p.get("verbs"):  # "T 조각 줄래?" 처럼 질문 모양이어도 부탁이면 계획으로
        return False
    if not (p.get("objects") or _SLOT.search(t)):
        return True
    flat = re.sub(r"\s+", "", t)
    if (
        t.endswith("?")
        or any(w in flat for w in _ASK_WORDS)
        or re.search(r"[SsHh][1-9](?:칸)?(?:에는|은|는)[.!]*$", flat)
    ):
        return True
    return any(w in flat for w in _SOCIAL)


def _cls(obj_id: str) -> str:
    return re.sub(r"_\d+$", "", obj_id)


def _piece(obj_id: str, world: dict) -> str:
    """물건 id → "빨간 V 조각". 색을 모르면 이름만, 모르는 물건은 id 그대로."""
    o = world.get(_cls(obj_id)) or {}
    name = o.get("display_name") or obj_id
    color = o.get("color")
    return f"{_COLOR_ADJ.get(color, color)} {name}" if color else name


def _josa(word: str, with_batchim: str, without: str) -> str:
    """마지막 글자 받침에 따라 조사 고르기 ("조각은" · "칸에는")."""
    ch = word[-1] if word else ""
    has = "가" <= ch <= "힣" and (ord(ch) - 0xAC00) % 28 != 0
    return with_batchim if has else without


def facts(ws: dict | None, world: dict, doing: str = "") -> str:
    """모델에 줄 사실 줄들. 좌표는 넣지 않는다 (칸 이름만)."""
    from app.ui import logic

    lines = []
    if not ws:
        lines.append("[작업대] 카메라로 작업대를 아직 못 봤어요 (조각 위치를 몰라요)")
    else:
        here = logic.visible_objects(ws)
        seen = [
            f"{_piece(i, world)} {s} 칸" if s else f"{_piece(i, world)} 칸 밖"
            for i, s in sorted(here.items())
        ]
        lines.append("[보이는 조각] " + (", ".join(seen) or "없음"))
        seen_cls = {_cls(i) for i in here}
        missing = [
            _piece(k, world) for k, o in world.items() if o.get("color") and k not in seen_cls
        ]
        lines.append("[안 보이는 조각] " + (", ".join(missing) or "없음"))
        slots = ws.get("slots") or {}
        empty = sorted(sid for sid, s in slots.items() if not s.get("occupied_by"))
        lines.append("[빈 칸] " + (" ".join(empty) or "없음"))
        for rid, r in sorted((ws.get("robots") or {}).items()):
            if r.get("holding"):
                lines.append(f"[로봇] {rid} 쥐고 있음: {_piece(r['holding'], world)}")
    lines.append(f"[지금 하는 일] {doing or '쉬는 중'}")
    return "\n".join(lines)


def _visible_line(here: dict, world: dict) -> str:
    if not here:
        return "지금 보이는 조각이 없어요."
    # 수납칸(S) → 전달 칸(H) → 칸 밖 순서로
    order = sorted(
        here.items(), key=lambda kv: (kv[1] is None, (kv[1] or "")[:1] != "S", kv[1] or "", kv[0])
    )
    items = ", ".join(f"{_piece(i, world)}({s} 칸)" if s else _piece(i, world) for i, s in order)
    return f"지금 보이는 조각은 {len(here)}개예요: {items}."


def rule_answer(text: str, ws: dict | None, world: dict, doing: str = "") -> str | None:
    """작업대 상태로 바로 답할 수 있는 사실 질문이면 그 대답, 아니면 None (모델로)."""
    from app.ui import logic

    text = expand_color_question(text)
    flat = re.sub(r"\s+", "", text)
    if _DOING.search(flat):
        if doing:
            return f"지금 {doing}{_josa(doing, '을', '를')} 하고 있어요."
        return "지금은 쉬고 있어요. 필요한 조각이 있으면 말씀해 주세요."
    slots = list(_SLOT.finditer(text))
    slot = slots[0] if slots else None
    for candidate in slots[1:]:
        if _CORRECT_SLOT.fullmatch(text[slot.end() : candidate.start()]):
            slot = candidate
    objs = [o for o in planner.parse_utterance(text, world).get("objects") or [] if o in world]
    asks_see = any(w in flat for w in _SEE)
    if not (slot or (objs and any(w in flat for w in _WHERE)) or asks_see):
        return None
    if not ws:
        return NO_CAMERA
    here = logic.visible_objects(ws)
    if slot:
        sid = f"{slot.group(1).upper()}{slot.group(2)}"
        inside = [i for i, s in sorted(here.items()) if s == sid]
        if not inside:
            return f"{sid} 칸은 비어 있어요."
        names = ", ".join(_piece(i, world) for i in inside)
        return f"{sid} 칸에는 {names}{_josa(names, '이', '가')} 있어요."
    if objs:
        said = []
        for cls in objs:
            name = _piece(cls, world)
            at = [s for i, s in sorted(here.items()) if _cls(i) == cls]
            if not at:
                said.append(f"{name}{_josa(name, '은', '는')} 지금 안 보여요.")
            elif len(at) > 1:
                locations = ", ".join(f"{s} 칸" if s else "칸 밖" for s in at)
                said.append(
                    f"{name}{_josa(name, '은', '는')} {len(at)}개 보여요. 위치는 {locations}."
                )
            elif at[0]:
                said.append(f"{name}{_josa(name, '은', '는')} {at[0]} 칸에 있어요.")
            else:
                said.append(f"{name}{_josa(name, '은', '는')} 보이는데 칸 밖에 있어요.")
        return " ".join(said)
    return _visible_line(here, world)


def described_piece(text: str, ws: dict | None, world: dict) -> str | None:
    """위치 질문에서 실제로 하나만 확인된 조각의 이름."""
    from app.ui.logic import visible_objects

    text = expand_color_question(text)
    if not ws or _SLOT.search(text) or not any(word in text for word in _WHERE):
        return None
    objects = planner.parse_utterance(text, world).get("objects") or []
    if len(objects) != 1:
        return None
    piece = objects[0]
    if sum(_cls(obj_id) == piece for obj_id in visible_objects(ws)) == 1:
        return _piece(piece, world)
    return None


def _clean(out: str, heard: str = "") -> str:
    """모델 글에서 말할 문장만: 따옴표 · 줄바꿈 정리, 군말 문장 빼고 앞 2문장."""
    t = (out or "").strip().strip("\"'“”‘’").strip()
    if not t or t.startswith(("{", "[")):
        return ""
    t = " ".join(t.split())
    if "→" in t:  # "사람 말 → 대답" 꼴로 되받아 적으면 대답만
        t = t.rsplit("→", 1)[1].strip()
    if t.startswith("천만에요") and not any(w in heard for w in ("고마", "감사")):
        t = t.removeprefix("천만에요").lstrip(" .,!")  # 고맙다는 말이 아닌데 붙인 것
    parts = [p.strip() for p in re.findall(r"[^.!?。]+[.!?。]?", t) if p.strip()]
    if "쉬" not in heard:
        parts = [p for p in parts if not _FILLER.search(p)]
    return " ".join(parts[:2])


def reply(
    text: str,
    ws: dict | None,
    world: dict,
    generate: Callable[[list[dict]], str],
    doing: str = "",
) -> dict:
    """질문에 대한 대답. 사실 질문은 규칙, 그 밖은 generate(messages) → 모델 글자."""
    said = rule_answer(text, ws, world, doing) or talk_rule(text)
    if said:
        return {"text": said, "route": "rule"}
    messages = [{"role": "system", "content": SYSTEM}]
    for q, a in EXAMPLES:
        messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
    messages += [
        # 작업대 목록은 주지 않는다 — 작업대 질문은 규칙이 답하고, 모델은 상관없는 말에도
        # 목록을 옮겨 적었다 (작업 3.5 실험)
        {"role": "user", "content": f"[사실]\n[지금 하는 일] {doing or '쉬는 중'}\n\n사람: {text}"},
    ]
    try:
        said = _clean(generate(messages), text)
    except Exception:  # 모델 없음 · 오류 — 정해진 문장으로
        said = ""
    why = bad_talk(said, doing, text)
    if why is None:
        return {"text": said, "route": "llm"}
    return {"text": _fallback(text), "route": "fallback", "dropped": why}
