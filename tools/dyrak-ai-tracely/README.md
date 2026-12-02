# Dyrak AI Development × Tracely (изолирана интеграция)

Този модул е **отделна система за наблюдение и регресионни тестове на кодиращи AI агенти**.
Разположен е в наличното репо AgentGPT като самостоятелен инструмент, а не като
зависимост на основното приложение. **Няма връзка с dyrakDGram, Telegram TDLib,
сесии, пароли, чатове или криптиране.** Нищо не се стартира автоматично.

## Реализирано

1. **Отделна Tracely услуга:** manage.py клонира публичния MIT проект в
   игнорирана от Git локална папка, проверява точен upstream commit
   8c5c3d7e4ace9d8e2735049c8cfb8a4d91a6e1d4 и генерира собствен
   docker-compose.dyrak-local.yml. Всичките осем публични порта се
   свързват единствено към 127.0.0.1. AUTH_MODE=local е задължителен.
   SESSION_SECRET и SECRETS_ENCRYPTION_KEY се генерират локално
   във .runtime/tracely.local.env извън Docker build context и
   никога не се комитват. Използването на upstream има неговите
   собствени лицензни условия и изисква преглед на точния commit.
2. **Офлайн Rust/C++ регресии:** gate.py компилира изрично одобрени
   синтетични fixture файлове и проверява изход, статус, overflow и
   невалиден вход. Не изпраща заявки към LLM, външен API или Tracely.
   Генерира отчет само с allowlisted метаданни, fingerprint на грешките
   и групи от повтарящи се провали. Няма сурови промптове, код,
   stdout/stderr или пътища до частни файлове.
3. **Създаване на бъдещи регресии:** при провал генерира кандидати от
   вече одобрените синтетични примери. След преглед може да ги прехвърлиш
   във fixtures/promoted.json чрез gate.py promote. Никога не превръща
   непроверен потребителски текст автоматично в изпълним код.
4. **Реални агентни изпълнения (метаданни):** events.py record добавя
   само разрешени идентификатори и класификация на резултата в
   .runtime/agent-events.jsonl. events.py clusters групира повторени
   грешки между сесиите. Не записва промптове, код или аргументи.
5. **Tracely SDK мост (opt-in):** emit.py предава само преизградени
   allowlisted метаданни към localhost чрез официалния Python SDK,
   instrument=False, redact=True. Потребителят трябва изрично да
   инсталира SDK, стартира Tracely и създаде личен ingest key.
6. **GitHub Actions gate:** .github/workflows/dyrak-ai-regressions.yml
   пуска unit/privacy тестовете и компилация на Rust/C++ без никакви
   секрети. Провал връща non-zero; GitHub трябва отделно да конфигурира
   проверката като required status check, за да забрани merge.
   Workflow е ограничен до тази папка и не засяга други репота.

## Локална инсталация на Windows 11 / Linux / macOS

Нужни: Git, Docker + Docker Compose V2, Python 3.10+.
Само за Rust/C++ тестовете: rustc и g++.
Командите са от корена на AgentGPT.

Първо провери файловете и изгради локалната конфигурация:

~~~bash
python tools/dyrak-ai-tracely/manage.py prepare
~~~

Това клонира pinned Tracely и генерира .env, но НЕ стартира Docker.
Трябва да имаш свободни портове 3001, 8000, 5432, 6380, 8123, 9000,
9001 и 9009. За пускане:

~~~bash
python tools/dyrak-ai-tracely/manage.py up
python tools/dyrak-ai-tracely/manage.py status
~~~

Отвори **http://127.0.0.1:3001**. Създай локален акаунт и
работно пространство, после ingest API ключ от настройките.
Tracely работи със собствени контейнери и данни в
tools/dyrak-ai-tracely/.runtime/tracely-upstream/.data;
провери настройките на Docker Desktop, преди да използваш реални
данни. Стоп (не изтрива volumes):

~~~bash
python tools/dyrak-ai-tracely/manage.py down
~~~

**Внимание:** стандартният upstream Docker Compose има примерни
пароли за инфраструктурните услуги. Тук всички портове са ограничени
до localhost, а auth е включен. Това е среда за разработка, НЕ
сертифициран production deployment или независим одит.

## Офлайн регресии и автоматично откриване на повтарящи се грешки

~~~bash
python -m unittest discover -s tools/dyrak-ai-tracely -p "test_*.py" -v
python tools/dyrak-ai-tracely/gate.py gate
~~~

Проверява 2 синтетични програми (Rust + C++), по 4 сценария:
нормален резултат, отрицателни стойности, невалиден вход, overflow.
Отчет и подготвени кандидати:
- .runtime/gate-report.json
- .runtime/regression-candidates.json

Оценяването на **нови реално генерирани програми** изисква разработчикът
изрично да добави доверени синтетични fixtures под fixtures/ и валидни
очаквани резултати в cases.json / promoted.json; не се изпълнява
произволен LLM код в основната GitHub CI. За истинско производство
на тестове от поверителни траси е необходима отделна изолирана
машина и човешки преглед.

Пример за регистриране на технически резултат на реален агент
(тук няма извикване на модел, то се прави в твоя runner):

~~~bash
python tools/dyrak-ai-tracely/events.py record --agent qwen3-coder --task synthetic-rust-001 --language rust --reason compile_error
python tools/dyrak-ai-tracely/events.py record --agent qwen3-coder --task synthetic-rust-002 --language rust --reason compile_error
python tools/dyrak-ai-tracely/events.py clusters
~~~

Това създава локален отчет с един повторен failure cluster.
За успешно изпълнение използвай --reason ok.

### Предаване на обезличени метаданни към локалния Tracely

Инсталирай SDK *от вече закрепения upstream checkout* в отделна
Python virtual environment:

~~~bash
python -m pip install -e tools/dyrak-ai-tracely/.runtime/tracely-upstream/sdk
~~~

Постави ingest key **само в локална променлива на средата**:
- PowerShell: $env:TRACELY_INGEST_KEY = "твоят_ключ"
- Bash: export TRACELY_INGEST_KEY="твоят_ключ"

После изрично:

~~~bash
python tools/dyrak-ai-tracely/emit.py --agent-events tools/dyrak-ai-tracely/.runtime/agent-events.jsonl
~~~

Изходящият адрес е само http://127.0.0.1:8000. При неуспешна връзка
SDK може да върне асинхронно грешка, затова приеми доставката за
потвърдена едва след като видиш записа в локалния dashboard.
Никога не включвай автоматично инструментуване на Telegram клиенти.

## Ограничения / приемателни проверки

- Интеграцията **не се вгражда в runtime на AgentGPT**. Това е
  независим QA harness. Връзката към конкретен Qwen/Unsloth coding
  runner изисква runner-ът да извиква events.py с разрешени метаданни.
- Tracely има собствени evaluator-и, replay и scenario CI gate, но те
  няма да функционират без локален backend, ingest key, настроени
  модели/сценарии и реални данни. Този PR не твърди, че Tracely
  автоматично оценява компилирането на всички AI модели.
- GitHub Actions проверява този AgentGPT repo, **не автоматично
  dyrakDGram, Dyrak Racing или други repositories**. За всеки отделен
  проект е нужна отделна GitHub Actions интеграция.
- За блокиране на PR дори при административен merge, включи required
  status check **Offline Rust and C++ agent regressions** и настрой
  bypass политики в GitHub branch rules.
- Класът на грешката се регистрира локално. Няма обещание за 100%
  достоверност на оценител, нито че фиксирани replay fixtures измерват
  качеството на различни LLM модели.
- Не използвай реални Telegram експорти, поверителен изходен код,
  пароли, email адреси, потребителски промптове или продължителни
  stack traces в този базов harness.

Лицензът на наличния AgentGPT repo остава GPL-3.0;
Tracely upstream е MIT и не е копиран или vendor-нат в този PR.
