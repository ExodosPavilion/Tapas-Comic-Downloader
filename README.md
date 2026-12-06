# Tapastic-Comic-Downloader
This is a downloader to download and update whole comics from https://tapas.io/. (Not official!)

## Attention:
**This script could be illegal in certain cases, please first read the terms of service on https://tapas.io/ !**

## Usage:
1. Installing python3 and needed modules:
 * Can be installed on Debian and Ubuntu and other Linux distribution that use 'apt' like this:
 ```
 # git clone https://github.com/TilCreator/Tapas-Comic-Downloader && cd Tapas-Comic-Downloader
 # apt install python3 python3-dev python3-pip libxml2-dev libxslt1-dev zlib1g-dev
 # pip3 install -r requirenments.txt
 # pip3 install -r requirenments_novel.txt  # If novels are expected to be downloaded
 ```
 * On Arch/Antergos:
 ```
 # git clone https://github.com/TilCreator/Tapas-Comic-Downloader && cd Tapas-Comic-Downloader
 # pacman -S python python-pip
 # pip install -r requirenments.txt
 # pip install -r requirenments_novel.txt  # If novels are expected to be downloaded
 ```
 * On Windows:
   * Install python from python.org
   * Open cmd
   * Navigate to repo location (needs to be downloaded)
   * Install needed modules:
      ```
      pip install -r requirenments.txt
      pip install -r requirenments_novel.txt  # If novels are expected to be downloaded
      ```
   * Execute the script
      ```
      python tapas-dl.py [-h/--help] [-f/--force] [-v/--verbose] URL/name [URL/name ...] [-o \output\path\]
      ```
      More exact usage in the next section
   * (thx @ [ONSKJ](https://github.com/ONSKJ) for help with Windows)
 + If someone got it running on another OS, please let me know!
2. Get input link
 * Go to the comic you want to download (any page)
 * Click on the comic name or thumbnail in the upper right corner to get the download URL or just use the name behind series in the url.
 * Examples: `https://tapas.io/series/Erma`, `RavenWolf`, ...
3. Start the download
 * Usage of `tapas-dl.py`:
 ```
 $ ./tapas-dl.py -h
 usage: tapas-dl.py [-h] [-f] [-v] [-r] [-c [PATH]] [-o [PATH]]
                    URL/name [URL/name ...]
 
 Downloads Comics from 'https://tapas.io'.
 If folder of downloaded comic is found, it will only update (can be disabled with -f/--force).
 
 positional arguments:
   URL/name              URL or URL name to comic
                         Go to the comic you want to download (any page)
                         Rightclick on the comic name in the upper left corner and select "Copy linkaddress" (Or similar) or just use the name behind series in the url
                         Examples: https://tapas.io/series/Erma, RavenWolf, ...
 
 optional arguments:
   -h, --help            show this help message and exit
   -f, --force           Disables updater.
   -v, --verbose         Enables verbose mode.
   -r, --restrict-characters
                         Removes '? < > \ : * | " ^' from file names
   -c [PATH], --cookies [PATH]
                         Optional cookies.txt file to load, can be used to allow the script to "log in" and circumvent age verification.
   -o [PATH], --output-dir [PATH]
                         Output directory where comics should be placed.
                         If left blank, the script folder will be used. 
 ```
 * The script will create an folder with the name and urlName (`name [urlName]`) of the comic in the current shell location (like git) and download the images of every chapter into their own folder (`001 - Episode 1 - #id`, with `001.jpg`, `002.jpg`, ...).
 * If the script finds an folder with the name of the comic, it will only update, this can be disabled with `-f/--force`.
 * To get the verbose output use `-v/--verbose`.
 * To specify an base output path use `-o/--output-dir \desired\path` (If not specified, files and folders will be created where the script was run.)
 * On some file systems (expecialy Windows ones) some characters are unsupportet, if you run into problems with that use the -c, --restrict-characters option


## Helper script (`tdl-helper.py`)
`tdl-helper.py` keeps track of the series you follow in `database.json` and packages comics as one cbz file per chapter (`Ch001 - Episode 1.cbz`, ...).
Settings are in `config.json` (created on the first run). Set `"outputFormat"` to `"folders"` to get one folder of images per chapter instead.
 ```
 python tdl-helper.py add URL/name [URL/name ...]   # track and download series
 python tdl-helper.py add -i links.txt              # one URL/name per line, lines starting with '#' are skipped
 python tdl-helper.py update [--force]              # download new chapters of everything tracked (once every 24 hours unless forced)
 python tdl-helper.py check                         # show how many new chapters there are, without downloading
 python tdl-helper.py list                          # table of the tracked series
 python tdl-helper.py show URL/name [--metadata]    # details of a series (and its MangaUpdates metadata)
 python tdl-helper.py remove URL/name               # stop tracking (files are kept)
 ```
 * `--format cbz|folders` overrides the config for one run.
 * Set `"useCookies": true` in the config to use `cookies.txt` (needed for chapters you have unlocked).
 * Locked chapters are skipped and picked up once they are free or unlocked.

### Metadata from MangaUpdates (`tdl-metadata.py`)
When the helper downloads a series it looks it up on https://www.mangaupdates.com and puts the summary, year, writers/artists, genres, tags and the MangaUpdates link in the `ComicInfo.xml` of every cbz.
It rates how sure it is about the match:
 * **high**: the MangaUpdates entry links to the Tapas series, or the title and the creator both match
 * **medium**: the title (or one of the alternative titles) matches exactly
 * **low / none**: you are asked if the best guess is right. Answer `y`, `n` (then give the 7-character id from the MangaUpdates url, e.g. `gzipquz` in `mangaupdates.com/series/gzipquz/...`) or `s` to not fetch metadata for that series.

High and medium matches are used without asking. The result is saved in `database.json`, so a series is only looked up once.
 ```
 python tdl-helper.py metadata [URL/name ...]                # look up series without metadata (or with an unanswered question)
 python tdl-helper.py metadata URL/name --refresh            # look it up again
 python tdl-helper.py metadata URL/name --id gzipquz         # use this MangaUpdates series
 python tdl-helper.py metadata URL/name --skip               # don't fetch metadata for it
 python tdl-metadata.py "Title" [--author NAME] [--tapas-url URL/name] [--novel] [--json]   # just search, without the helper
 ```

### Browsing the database (`tdl-database.py`)
All the reading and writing of `database.json` is done by `tdl-database.py`. Run it on its own to browse the tracked series:
 ```
 python tdl-database.py [--data-dir PATH]
 ```
 * Pick a series by its number to see its details (creators, chapters, last episode, Tapas summary and genres).
 * From there `m` shows its MangaUpdates metadata (or why there is none), `r` stops tracking it (asks first, downloaded files are kept) and `b` goes back.
 * `f` filters the list by name, `q` quits.
