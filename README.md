# MR Studio

음악에서 **MR(반주)을 추출**하고, 보컬·드럼·베이스·기타·피아노·**박수/관중 소리**를 트랙별로 나눠서
켜고 끄며 들어 보고 저장하는 프로그램이에요.

- **무료**, API 키 필요 없음. 모든 처리는 내 컴퓨터 안에서 이뤄져요(음악 파일이 외부로 전송되지 않아요).
- Windows / Mac(Apple 칩) / Linux

![MR Studio 화면](docs/screenshot.png)
- 처음 분리할 때 AI 모델을 한 번만 내려받아요(최대 약 2GB). 그다음부터는 인터넷 없이 동작해요.

## 이렇게 써요

1. 음악 파일을 창에 끌어다 놓아요 (MP3, WAV, FLAC, M4A, MP4 같은 동영상도 돼요).
2. 무엇을 분리할지 고르고 **분리 시작**을 눌러요.
   - **박수·관중 소리**: 라이브 음원이면 꼭 켜세요. 박수, 환호, 관중 소리를 따로 빼내요.
   - **악기 분리**: 6가지(보컬·드럼·베이스·기타·피아노·그 외) / 4가지 고음질 / 보컬·MR만
   - **처리 방식**: 고품질(추천) / 빠르게(미리 들어 보기용)
3. 분리가 끝나면 트랙마다 **M(음소거)**, **S(이 트랙만 듣기)**, 볼륨을 조절하며 들어 봐요.
   - **MR 만들기** 버튼: 보컬과 박수를 한 번에 꺼요.
   - **원본 듣기**: 분리 전 소리와 바로 비교해요.
4. **지금 소리 저장**: 들리는 그대로 한 파일로 저장해요. **트랙별로 저장**: 모든 트랙을 각각 저장해요.
   결과는 `음악(Music)/MR Studio/곡 이름/` 폴더에 저장돼요.

## 음질을 지키는 방법

| 문제 | MR Studio가 하는 일 |
|---|---|
| 음질 저하 | 내부 처리는 전부 32비트 실수(float)로 하고, 원본의 샘플레이트(48kHz, 96kHz 등)를 그대로 유지해요. |
| AI가 만든 잡음 | 반주를 AI가 새로 만드는 대신 **원본에서 지울 소리만 빼요.** 켜 둔 트랙은 원본 그대로 남아요. 모든 트랙을 켜면 원본과 샘플 단위로 똑같아요. |
| 소리 깨짐(클리핑) | 저장할 때 소리가 최대 음량을 넘으면 전체 음량만 살짝 낮춰요(찌그러짐 없음). 몇 dB 낮췄는지 화면에 알려 줘요. |
| 16비트 저장 시 계단 잡음 | 디더링(dither)을 넣어서 저장해요. |
| 음소거할 때 '틱' 소리 | 볼륨이 부드럽게 바뀌도록 처리해요. |

AI 분리는 100% 완벽하지는 않아요. 보컬과 악기가 같은 음을 동시에 내는 구간에는 아주 약한 흔적이 남을 수 있어요.

## 사용하는 AI 모델 (모두 무료 공개 모델)

| 용도 | 모델 |
|---|---|
| 박수·관중 | Mel-Band RoFormer Crowd (aufr33 & viperx) |
| 보컬 (고품질) | Mel-Band RoFormer (Kimberley Jensen) |
| 보컬 (빠르게) | MDX-Net Kim Vocal 2 |
| 악기 6가지 | Demucs v4 htdemucs_6s |
| 악기 4가지 고음질 | Demucs v4 htdemucs_ft |

분리 엔진은 [python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator)(MIT)를 사용해요.
커뮤니티가 공개한 모델 중 일부는 상업적 이용에 제한이 있을 수 있어요. 개인적으로 쓰는 건 괜찮지만,
프로그램이나 결과물을 판매하려면 각 모델의 라이선스를 확인하세요.

## 처리 속도

그래픽카드가 없는 4코어 CPU 기준이에요. 코어가 많거나 최신 CPU면 더 빠르고, 오래되거나 메모리(RAM)가 8GB보다 적으면 더 느려요. 분리 중에는 메모리를 최대 약 4GB 써요.

| 설정 | 4분짜리 곡 |
|---|---|
| 빠르게 + 보컬/MR만 | 약 3분 |
| 고품질 + 6가지 악기 (박수 분리 안 함) | 약 16분 |
| 고품질 + 박수 분리 + 6가지 악기 | 약 28분 |

- **Mac(M1 이후)** 은 Apple 칩 가속을 자동으로 써서 훨씬 빨라요.
- **NVIDIA 그래픽카드**가 있으면 아래 '소스로 실행하기'에서 GPU용 PyTorch를 설치하면 10~30배 빨라져요.
  (설치 프로그램은 용량 때문에 CPU용으로 만들어요)

## 설치 파일 만들기 (GitHub Actions, 무료)

1. 이 폴더를 GitHub 저장소의 `main` 브랜치에 올려요.
2. 올릴 때마다 **Actions** 탭에서 자동으로 빌드돼요(약 20~40분).
3. `mr_studio/__init__.py`의 버전(`__version__`)이 처음 나온 번호면 **Releases**에 설치 파일이 올라와요.
   업데이트를 배포하려면 버전 숫자를 올려서(예: `1.0.1`) 다시 올리면 돼요.
   - `MR-Studio-Setup-1.0.0.exe` (Windows)
   - `MR-Studio-1.0.0-mac-arm64.dmg` (Mac, Apple 칩)
   - `MR-Studio-1.0.0-linux-x64.tar.gz` (Linux)

버전 숫자를 그대로 두고 올리면 릴리스는 새로 만들지 않고, 빌드 결과만 해당 실행 화면의 **Artifacts**에 남아요.

### 처음 실행할 때 보안 경고

코드 서명 인증서(유료)가 없는 프로그램이라 처음 한 번 경고가 떠요.

- **Windows**: "Windows의 PC 보호" → **추가 정보** → **실행**
- **Mac**: 앱을 **우클릭 → 열기** → **열기**. 그래도 열리지 않으면 터미널에서 아래 명령을 한 번 실행하세요.
  ```bash
  xattr -cr "/Applications/MR Studio.app"
  ```

## 소스로 실행하기 (개발용 / NVIDIA GPU 사용)

Python 3.10~3.13이 필요해요.

```bash
python -m venv .venv
```

Windows는 `.venv\Scripts\activate`, Mac/Linux는 아래 명령으로 가상환경을 켜요.

```bash
source .venv/bin/activate
```

NVIDIA 그래픽카드가 있으면 GPU용 PyTorch를 먼저 설치해요(없으면 건너뛰세요).

```bash
pip install torch --index-url https://download.pytorch.org/whl/cu128
```

```bash
pip install -r requirements.txt
```

```bash
python run.py
```

창 대신 웹 브라우저로 열려면 `python run.py --browser`, 설치 상태 점검은 `python run.py --selftest`.

## 파일 구조

```
mr_studio/
  app.py        프로그램 시작 (창 열기)
  server.py     화면과 엔진을 잇는 내부 서버 (127.0.0.1 전용)
  engine.py     분리 순서: 박수 → 보컬 → 악기, 나머지는 원본에서 계산
  audio_io.py   무손실 읽기/쓰기, 리샘플링, 저장 형식
  selftest.py   설치 점검
  web/          화면 (HTML/CSS/JS, Web Audio 믹서)
packaging/      설치 파일 만들기 (PyInstaller, Inno Setup, 아이콘)
.github/workflows/build.yml   Windows/Mac/Linux 자동 빌드
```

## 저장 위치

- 결과 파일: `음악(Music)/MR Studio/`
- 작업 기록과 AI 모델:
  - Windows `%LOCALAPPDATA%\MR Studio`
  - Mac `~/Library/Application Support/MR Studio`
  - Linux `~/.local/share/mr-studio`

프로그램을 지운 뒤 공간을 비우려면 위 폴더를 삭제하세요.

## 저작권 안내

저작권이 있는 곡에서 추출한 MR은 개인 연습이나 공연 준비용으로 쓰세요.
인터넷에 올리거나 배포하면 저작권 문제가 생길 수 있어요.
