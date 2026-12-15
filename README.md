# 늘봄학교 챗봇

늘봄학교 운영 자료를 검색해 Gemini가 한국어로 답변하는 Streamlit 앱입니다. 사이드바에서 검색 대상 PDF를 확인하고, 각 답변 아래에서 참고한 문서와 본문을 펼쳐 볼 수 있습니다.

## Python 3.13 환경 준비

저장소 루트에서 실행합니다. 아래 명령은 macOS와 Linux 기준입니다.

```bash
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt -r converter/requirements.txt
```

챗봇만 실행한다면 `python -m pip install -r requirements.txt`로 충분합니다. 변환기만 사용할 때는 `python -m pip install -r converter/requirements.txt`를 실행합니다. 두 앱의 공통 패키지 버전은 `requirements-common.txt`에서 관리합니다.

## API 키 설정

저장소 루트에 `.env` 파일을 만들고 아래 값을 본인의 키로 바꿉니다. 키를 저장소에 커밋하지 마세요.

```dotenv
OPENAI_API_KEY=your_openai_api_key
GOOGLE_API_KEY=your_google_api_key
```

- OpenAI의 `text-embedding-3-large`가 챗봇의 질문과 변환기에서 추출한 PDF 텍스트를 벡터로 변환합니다.
- Google Gemini가 질문과 검색된 본문을 받아 답변합니다. 기본 모델은 `gemini-3.5-flash-lite`이며 `.env`의 `GEMINI_MODEL`로 변경할 수 있습니다. 변환기에는 Google 키가 필요하지 않습니다.

## 챗봇 실행

```bash
python -m streamlit run streamlit_app.py
```

<http://localhost:8501>에서 질문을 입력합니다. 저장소에 포함된 `faiss_index/index.faiss`와 `faiss_index/index.pkl`을 그대로 사용할 수 있습니다. 앱은 pickle 파일을 역직렬화하므로 직접 만들었거나 출처를 신뢰할 수 있는 인덱스만 사용하세요.

## PDF 변환기 실행

```bash
python -m streamlit run converter/pdf_converter_app.py --server.port 8502
```

<http://localhost:8502>에서 색인에 포함할 PDF를 모두 선택하고 **변환 및 저장**을 누릅니다. **저장하면 기존 인덱스 전체가 교체됩니다.** 기존 자료를 보관하려면 `faiss_index`를 먼저 백업하세요. 저장 후 챗봇을 새로고침하면 문서 목록이 갱신됩니다.

텍스트를 추출할 수 있는 PDF가 필요합니다. 암호가 걸린 PDF는 잠금을 해제하고, 이미지로만 된 스캔 문서는 미리 문자를 인식시켜 주세요. 변환기는 50자 미만인 조각을 제외합니다.

## 검증

두 앱의 의존성을 모두 설치한 뒤 실행합니다. 테스트는 외부 API 호출을 모의 처리하고 새 인덱스는 임시 폴더에만 저장합니다.

```bash
python -m pip check
python -m unittest discover -s tests -v
```
