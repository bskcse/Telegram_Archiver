# Telegram Archiver GUI

Aplikacja desktopowa do archiwizowania własnych grup i kanałów Telegrama. Łączy się przez oficjalne API przy użyciu Telethona, zapisuje czaty w lokalnej bazie SQLite i pobiera dokumenty dowolnego rozszerzenia oraz zdjęcia.

## Najważniejsze funkcje

- GUI w PySide6; operacje sieciowe nie blokują okna.
- Logowanie zapisaną sesją, numerem telefonu albo kodem QR, z obsługą 2FA.
- Lista grup, kanałów, czatów prywatnych i botów z filtrowaniem.
- Lista **Tematów/wątków forum** z paginacją; operacje tylko dla świadomie wybranego tematu.
- Osobne checkpointy, liczniki i eksport dla każdego tematu; brak synchronizacji całej grupy forum.
- Lokalny podgląd czatu, wyszukiwanie, filtr załączników i stronicowanie.
- Pobieranie wszystkich dokumentów — bez białej listy rozszerzeń — oraz zdjęć.
- Trwały status każdego pliku: oczekuje, pobieranie, pobrano lub błąd.
- Wznawianie po zamknięciu aplikacji bez ponownego pobierania kompletnych plików.
- Odtwarzanie zapisanego procentu i liczby pobranych bajtów od razu po wybraniu tematu.
- Wybór formatów do pobrania na podstawie rozszerzeń wykrytych w temacie, zapamiętywany osobno dla każdego wątku.
- Zakres dat synchronizacji i pobierania w czasie lokalnym, z datą końcową włącznie, zapamiętywany osobno dla każdego tematu.
- Ponowne odczytywanie starszych okresów bez cofania checkpointu zwykłej synchronizacji.
- Potwierdzanie zmiany folderu i sprawdzanie zgodnych plików w nowej lokalizacji przed pobraniem.
- Pliki `.part` podczas pobierania i atomowa zmiana nazwy dopiero po sukcesie.
- Wykrywanie usuniętych i niepełnych plików lokalnych.
- Pauza, wznowienie, anulowanie i ponawianie nieudanych pobierań.
- Eksport czatu do JSON, CSV i czytelnego TXT.
- Dziennik zdarzeń w GUI oraz log techniczny na dysku.
- Natywne szyfrowanie AES przez `cryptg` zamiast wolnego fallbacku `pyaes`.
- Szybkie podsumowanie postępu z SQL bez sprawdzania tysięcy plików przy każdym kliknięciu tematu.
- Zbiorczy indeks katalogów lokalnych i sieciowych zamiast pojedynczych odwołań `stat` do każdego pliku.
- Czyszczenie historii i checkpointu wybranego tematu bez usuwania plików z dysku.
- Pomiar przepływu bajtów: prędkość chwilowa i średnia, postęp procentowy, aktywne pliki i ETA.
- Responsywne panele i kolumny, przewijana strona logowania oraz przycisk anulowania poza obszarem QR.

## Szybkie uruchomienie — Windows

Wymagany jest Python 3.11 lub nowszy oraz Internet podczas instalacji pakietów.

1. Otwórz `uruchom.bat`.
2. Przy pierwszym uruchomieniu skrypt utworzy `.venv` i zainstaluje zależności.
3. W oknie aplikacji uzupełnij dane API i wybierz metodę logowania.

Ręczne uruchomienie z już przygotowanego środowiska:

```powershell
cd C:\Github_Telegram_Archiver
.\.venv\Scripts\python.exe main.py
```

Pełna instalacja ręczna:

```powershell
cd C:\Github_Telegram_Archiver
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## Dane API Telegrama

1. Wejdź na https://my.telegram.org/auth.
2. Otwórz **API development tools**.
3. Utwórz aplikację i skopiuj `api_id` oraz `api_hash`.
4. Wprowadź je w oknie Telegram Archivera.

Nie są to dane do konta botów ani token BotFathera. Nie udostępniaj `api_hash`, haseł, kodów logowania ani pliku sesji.

## Jak korzystać

1. **Połącz z zapisaną sesją** — po wcześniejszym zalogowaniu.
2. Przy pierwszym użyciu wybierz **telefon** albo **kod QR**. Jeśli konto ma 2FA, program poprosi również o hasło chmury.
3. Po autoryzacji lista dialogów zostanie pobrana automatycznie. Później użyj **Odśwież listę z Telegrama**.
4. Wybierz grupę, np. „Książki”.
5. Jeżeli grupa jest oznaczona jako **Forum**, poczekaj na listę **Tematy / wątki** i kliknij jeden temat. Samo pobranie listy tematów nie synchronizuje ich wiadomości. Przed wyborem tematu przyciski operacji są zablokowane.
6. **Synchronizuj temat** zapisuje nowe wiadomości tylko z tego wątku i wykrywa jego załączniki. W zwykłym czacie przycisk działa dla zakresu „Cały czat”. Opcjonalnie zaznacz **„Ogranicz do zakresu dat”** i wybierz daty `Od` oraz `Do (włącznie)` przed synchronizacją.
7. **Pobierz pliki tematu** najpierw synchronizuje nowe wiadomości wybranego wątku, a następnie pobiera wyłącznie jego nieukończone załączniki. Pozostałe tematy nie są skanowane.
8. **Formaty** otwiera listę rozszerzeń wykrytych w wybranym zakresie wraz z liczbą plików, ich rozmiarem i liczbą ukończonych elementów. Zaznacz tylko te, które chcesz pobrać teraz. Wybór jest zapamiętywany osobno dla każdego tematu, więc później możesz wrócić i dobrać kolejne formaty.
9. **Ponów nieudane** uruchamia ponownie pliki oznaczone jako błędne tylko w wybranym zakresie i przy aktywnym filtrze formatów.
10. Dwukrotne kliknięcie pobranej wiadomości otwiera lokalny plik. Przycisk **Otwórz katalog** pokazuje folder grupy.
11. **Eksportuj wybrany zakres** zapisuje wiadomości wybranego tematu albo całego zwykłego czatu, nie tylko aktualną stronę podglądu.
12. **Wyczyść historię z bazy…** usuwa wiadomości, statusy i checkpoint tylko wybranego zakresu po dodatkowym potwierdzeniu. Nie usuwa plików z dysku. Następna synchronizacja rozpocznie ten zakres od początku, a istniejące pliki zostaną ponownie rozpoznane przed pobraniem. Pozostałe tematy nie są zmieniane. Zwolnione strony SQLite są ponownie wykorzystywane; operacja nie musi od razu zmniejszać pliku bazy.

Pauza zaczyna działać przed kolejnym plikiem. Anulowanie przerywa aktywne zadania; nieukończone pozostają w kolejce.

## Gdzie są dane

Na Windows konfiguracja, sesja i baza znajdują się w:

```text
%LOCALAPPDATA%\TelegramArchiver\
├── library.db
├── settings.json
├── telegram.session
└── logs\archiver.log
```

Domyślny katalog pobranych danych:

```text
%USERPROFILE%\Downloads\TelegramArchiver\
├── Nazwa grupy [-100…]\media\
└── exports\
```

Katalog pobierania można zmienić w GUI. Przed akceptacją program pokazuje poprzednią i nową ścieżkę oraz pyta, czy użyć nowego folderu. Po zatwierdzeniu sprawdza w nim pliki o oczekiwanych nazwach i rozmiarach: zgodne oznacza jako pobrane, a brakujące kieruje do weryfikacji lub pobrania. Odrzucenie zmiany zachowuje poprzedni katalog. Wykryta jest również ręczna zmiana ścieżki w konfiguracji przed uruchomieniem aplikacji.

`api_hash` jest zapisywany w sejfie systemowym przez `keyring`. Jeżeli sejf jest niedostępny, aplikacja zapisuje go awaryjnie w lokalnej konfiguracji i zaznacza to w dzienniku. Plik `telegram.session` również jest wrażliwy — umożliwia wykorzystanie autoryzowanej sesji.

Do testów lub przenośnej konfiguracji można ustawić zmienną `TELEGRAM_ARCHIVER_DATA_DIR` na własny katalog danych.

## Jak działa wznawianie

Wiadomości, checkpoint ostatniego ID i wpisy kolejki są zapisywane transakcyjnie w `library.db`. Grupa forum ma osobny checkpoint dla każdego tematu, więc synchronizacja jednego wątku nie zmienia postępu pozostałych. Ukończenie pliku jest rejestrowane dopiero po sprawdzeniu jego rozmiaru i atomowym przeniesieniu z `.part`.

Przy pierwszym uruchomieniu tej wersji dotychczasowa baza aplikacji jest automatycznie migrowana do schematu 3 bez usuwania danych. Rozszerzenia są obliczane z zapisanych nazw plików i mogą być używane w filtrach. Starsze wpisy, których nie można wiarygodnie przypisać do tematu, są dostępne jako „Starsze nieprzypisane — tylko podgląd”.

Przy kolejnym pobieraniu program pomija tylko wpisy `completed`, których plik nadal istnieje i ma zgodny rozmiar. Brakujący lub zmieniony plik wraca do kolejki. Zadania przerwane w trakcie pobierania również wracają do stanu oczekiwania.

## Zakres dat synchronizacji i pobierania

Po zaznaczeniu **„Ogranicz do zakresu dat”** pola `Od` i `Do (włącznie)` sterują zarówno synchronizacją, jak i pobieraniem plików. Daty są wprowadzane w czasie lokalnym. Dzień początkowy jest uwzględniony od północy, a dzień końcowy do końca dnia; w bazie granice są przeliczane na UTC.

Włączony zakres pozwala ponownie odczytać starsze wiadomości nawet po wcześniejszej synchronizacji tematu do najnowszych wpisów. Nie cofa on normalnego checkpointu — kolejna synchronizacja bez zakresu nadal zacznie od ostatniego nowego ID. Powtórne odczytanie tych samych wiadomości nie tworzy duplikatów w bazie, a istniejące kompletne pliki nie są pobierane ponownie.

Zakres jest zapamiętywany osobno dla każdego tematu w `settings.json` pod kluczem `date_filters`. Wpływa również na listę wykrytych formatów oraz podsumowanie postępu. Odznaczenie opcji przywraca zwykłą synchronizację przyrostową i pobieranie bez ograniczeń dat.

## Wydajność i pomiar prędkości

Zależności zawierają natywny pakiet `cryptg==0.6.1`. Telethon używa go do szyfrowania i deszyfrowania AES zamiast znacznie wolniejszej implementacji `pyaes`. Przy starcie dziennik oraz dolny panel GUI pokazują wykryty backend, np. `cryptg (natywny)`. Jeżeli widnieje `pyaes (wolny)`, należy ponownie zainstalować zależności z `requirements.txt`.

Podczas pobierania dolny panel pokazuje postęp bajtów, liczbę aktywnych plików, prędkość chwilową oraz ETA. Podpowiedź nad wskaźnikiem zawiera średnią prędkość i postęp każdego aktywnego pliku. Wartości `Mb/s` oznaczają megabity, a `MB/s` megabajty na sekundę. Prędkość chwilowa jest liczona w krótkim oknie czasu, a średnia obejmuje całe zadanie. ETA jest szacunkiem i może się zmieniać wraz z prędkością.

Obecna zmiana nie włącza jeszcze równoległych segmentów pojedynczego pliku ani nie zmienia liczby równoległych pobrań. Pozwala natomiast wiarygodnie zmierzyć efekt natywnego AES przed ewentualną dalszą optymalizacją.

## Optymalizacja odczytu plików i rozmiar środowiska

Wybór tematu i wyświetlenie zapisanego postępu korzysta wyłącznie ze zbiorczego podsumowania SQL, bez odwołań do systemu plików. Jest to szczególnie ważne przy katalogach na udziałach sieciowych/NAS. Rzeczywista kontrola fizycznych plików odbywa się przed pobraniem. `LocalFileIndex` listuje każdy katalog najwyżej raz w ramach jednej operacji i przechowuje rozmiary w pamięci, zamiast wykonywać osobne `is_file()` i `stat()` dla każdego rekordu. Usunięcie pliku między operacjami zostanie wykryte przy kolejnej kontroli pobierania.

Projekt używa `PySide6-Essentials` zamiast pełnego zestawu PySide6 z Addons, PDF i WebEngine. Import `from PySide6...` pozostaje bez zmian, ale niewykorzystywane biblioteki przeglądarki Qt nie są instalowane. Znacznie zmniejsza to katalog `.venv`; nie wpływa na dane aplikacji ani pobrane pliki.

## Testy

```powershell
cd C:\Github_Telegram_Archiver
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
```

Testy używają tymczasowych baz i fałszywego klienta Telethona. Nie potrzebują konta ani danych API. Test GUI korzysta z trybu Qt `offscreen`.

## Struktura

- `main.py` — punkt uruchomienia.
- `telegram_archiver/telegram_service.py` — Telethon, synchronizacja i pobieranie.
- `telegram_archiver/database.py` — schemat SQLite, checkpointy i statusy.
- `telegram_archiver/workers.py` — wątki Qt i eksport.
- `telegram_archiver/gui/` — logowanie i główny interfejs.
- `telegram_archiver/exporting.py` — eksport strumieniowy.
- `tests/` — testy automatyczne.

## Bezpieczeństwo przed publikacją

Nie dodawaj do repozytorium plików `telegram.session`, `settings.json`, `state.json`, bazy `library.db`, katalogów z pobranymi danymi ani żadnych haseł i kodów logowania. Plik `.gitignore` wyklucza lokalne środowiska i dane użytkownika. Przed publikacją sprawdź także historię Git, jeżeli wcześniej znalazłyby się w niej dane wrażliwe.

Testy automatyczne uruchamiają się lokalnie oraz przez GitHub Actions na Windows z Pythonem 3.13 i Qt w trybie `offscreen`. Nie potrzebują konta Telegrama ani danych API.

## Autor

Rozwój aplikacji GUI i kolejnych funkcji: **FatBastard**, 2026.

## Ograniczenia

Program widzi wyłącznie dialogi dostępne dla zalogowanego konta i respektuje ograniczenia oraz limity Telegrama. Duże archiwum może wymagać dużo czasu i miejsca na dysku. Niniejsza wersja nie wykonuje automatycznej synchronizacji w tle i nie obsługuje czatów sekretnych. Należy szanować zasady grup, prawa innych osób i przepisy dotyczące danych.
