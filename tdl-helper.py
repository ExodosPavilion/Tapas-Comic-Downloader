#!/bin/env python3

import argparse, http.cookiejar, importlib.util, json, os, re, shutil, subprocess, sys, zipfile
from datetime import datetime, timedelta
from xml.etree import ElementTree
from xml.sax.saxutils import escape
from pyquery import PyQuery as pq
import requests

'''
This is meant to be a helper script meant to add some features for the tapas-dl.py script
I will edit the original script to assist with the additional functionality I'm adding
However I wish for the original script to run independently when necessary and the helper script to simply help it along

This script implements the following:
 - A Json based database to keep track of downloaded comics/novels (handled by tdl-database.py, which can also browse it)
 - Auto organization of images retrived from the website
    - Either one cbz file per chapter (default) or one folder per chapter
 - Option to provide a file with links the script needs to get chapters from
 - Option to check for updates since last run
    - And do so without downloading the chapters
        - The last downloaded page id is saved in the database and passed to tapas-dl with -a/--after-id
 - Metadata from mangaupdates (through tdl-metadata.py) that ends up in the ComicInfo.xml of the cbz files
'''

scriptDir = os.path.dirname(os.path.abspath(__file__))
tapasDlPath = os.path.join(scriptDir, 'tapas-dl.py')

# tdl-metadata.py can't be imported normally because of the '-' in its name
metadataSpec = importlib.util.spec_from_file_location('tdlMetadata', os.path.join(scriptDir, 'tdl-metadata.py'))
tdlMetadata = importlib.util.module_from_spec(metadataSpec)
metadataSpec.loader.exec_module(tdlMetadata)

# All the database work is done by tdl-database.py (loaded the same way)
databaseSpec = importlib.util.spec_from_file_location('tdlDatabase', os.path.join(scriptDir, 'tdl-database.py'))
tdlDatabase = importlib.util.module_from_spec(databaseSpec)
databaseSpec.loader.exec_module(tdlDatabase)

# Matches the chapter folders tapas-dl downloads into, '{pageNo} - {page title} - #{page id}'
# with the images inside named '{imgOfPageNo}.{ext}'
chapterFolderPattern = re.compile(r'^(\d+) - (.*) - #(\d+)$')
chapterImagePattern = re.compile(r'^(\d+)\.(\w+)$')

# Matches the image names older versions of tapas-dl gave the files (all in the series folder)
# '{imgNo} - {pageNo} - {imgOfPageNo} - {page title} - #{page id}.{ext}'
imageNamePattern = re.compile(r'^(\d+) - (\d+) - (\d+) - (.*) - #(\d+)\.(\w+)$')

# --------------- CONFIG ACTIONS  ---------------
# All funcitons that mess with the config
# dictionary and the config json file
# --------------- --------------- ---------------
defaultConfig = {
    "persistCharRestriction": False,
    "persistVerbose": True,
    "useCookies": False,
    "cookieTxtLocation": "cookies.txt",
    "changeOutput": True,
    "outputLocation": "DL-Dir",
    "outputFormat": "cbz"  # "cbz" or "folders"
}

def loadConfig(configJsonPath = 'config.json'):
    # Load the config data from the json file
    config = {}

    if os.path.isfile(configJsonPath):
        with open(configJsonPath) as file:
            config = json.load(file)

        # Add any settings that were added after the config file was made
        if any(key not in config for key in defaultConfig):
            config = {**defaultConfig, **config}
            saveConfig(config, configJsonPath)
    else:
        config = initConfig(configJsonPath)

    return config

def initConfig(configJsonPath = 'config.json'):
    # Initialize the config json file if it doesn't exist
    initConfig = dict(defaultConfig)

    saveConfig(initConfig, configJsonPath)

    return initConfig

def saveConfig(config, configJsonPath = 'config.json'):
    # Save the config data
    with open(configJsonPath, 'w') as file:
        json.dump(config, file, indent=4)

# --------------- --------------- ---------------
# --------------- CONFIG ACTIONS  ---------------

def resolvePath(path, baseDir):
    # Relative paths in the config are relative to the data folder, not where the script is run from
    return path if os.path.isabs(path) else os.path.join(baseDir, path)

def getOutputDir(config, dataDir):
    if config['changeOutput']:
        return resolvePath(config['outputLocation'], dataDir)
    return dataDir

def loadCommand(url = '', config = {}, dataDir = scriptDir, afterId = None):
    # Create a list for all the arguments that need to be called when running tapas-dl
    command = []
    if url != '' and config != {}:
        command = [sys.executable, tapasDlPath, url, '-e']
        if config['persistCharRestriction']:
            command.append('-r')
        if config['persistVerbose']:
            command.append('-v')
        if config['useCookies']:
            command.append('-c')
            command.append(resolvePath(config['cookieTxtLocation'], dataDir))
        if config['changeOutput']:
            command.append('-o')
            command.append(resolvePath(config['outputLocation'], dataDir))
        if afterId is not None:
            command.append('-a')
            command.append(str(afterId))

    return command

def callScript(command = [], dataDir = scriptDir):
    # Run the tapas-dl script and manage all relevant errors
    # tapas-dl looks for database.json in the folder it is run from, so run it from the data folder
    if(command != []):
        # Print our own output before tapas-dl's
        sys.stdout.flush()
        try:
            subprocess.check_call(command, stdout=sys.stdout, stderr=subprocess.STDOUT, cwd=dataDir)
            return True
        except subprocess.CalledProcessError as e:
            # Print a descriptive message for the custom error codes
            # (1 is also what python exits with when tapas-dl crashes)
            if e.returncode == 3:
                print("Not everything could be downloaded (see above), run again later to continue")
            elif e.returncode == 1 and not os.path.isfile(os.path.join(dataDir, 'database.json')):
                print("Database Missing: Make sure that the database exists before calling it")
            else:
                print("tapas-dl failed with return code:", e.returncode, "(see the error above)")

    return False

# --------------- PACKAGING ACTIONS ---------------
# All functions that turn the images tapas-dl
# downloads into cbz files or chapter folders
# --------------- ----------------- ---------------
def findSeriesFolder(outputDir, urlName):
    # tapas-dl names the folder '{name} [{urlName}]'
    if os.path.isdir(outputDir):
        for folderName in os.listdir(outputDir):
            if folderName.endswith(f' [{urlName}]') and os.path.isdir(os.path.join(outputDir, folderName)):
                return os.path.join(outputDir, folderName)

    return None

def getChapters(seriesPath):
    # Find the downloaded chapters in the series folder that still need packaging
    # Each chapter's 'imgs' maps the image number in the page to (order, path, ext)
    chapters = {}
    for fileName in os.listdir(seriesPath):
        filePath = os.path.join(seriesPath, fileName)

        # A chapter folder from tapas-dl (still downloading ones end in .part and don't match)
        match = chapterFolderPattern.match(fileName)
        if match is not None and os.path.isdir(filePath):
            pageNo, title, pageId = match.groups()
            imgs = {}
            for imageName in os.listdir(filePath):
                imageMatch = chapterImagePattern.match(imageName)
                if imageMatch is not None:
                    imgs[int(imageMatch.group(1))] = (0, os.path.join(filePath, imageName), imageMatch.group(2))
            chapters[int(pageId)] = {'pageNo': int(pageNo), 'pageNoWidth': len(pageNo), 'title': title, 'imgs': imgs, 'folder': filePath}
            continue

        # Loose images from older versions of tapas-dl
        match = imageNamePattern.match(fileName)
        if match is None or not os.path.isfile(filePath):
            continue

        imgNo, pageNo, imgOfPageNo, title, pageId, ext = match.groups()
        chapter = chapters.setdefault(int(pageId), {'pageNo': int(pageNo), 'pageNoWidth': len(pageNo), 'title': title, 'imgs': {}, 'folder': None})

        # If a page got downloaded twice (e.g. after a crash), the newest copy of each image wins
        previous = chapter['imgs'].get(int(imgOfPageNo))
        if previous is None or int(imgNo) > previous[0]:
            chapter['imgs'][int(imgOfPageNo)] = (int(imgNo), filePath, ext)

    return chapters

def removeChapterSource(chapter):
    # Remove what tapas-dl downloaded, once the chapter is packaged
    if chapter['folder'] is not None:
        shutil.rmtree(chapter['folder'])
    else:
        for order, imgPath, ext in chapter['imgs'].values():
            os.remove(imgPath)

def chapterName(chapter):
    # 'Ch001 - {title}', with more digits if the series has over 999 pages
    return 'Ch{} - {}'.format(str(chapter['pageNo'] + 1).zfill(max(3, chapter['pageNoWidth'])), chapter['title'])

def comicInfoXml(seriesName, number, title, pageId, pageCount, entry):
    # ComicInfo.xml is read by comic readers like Komga, Kavita and Tachiyomi
    # The page id is kept in the notes so the helper can find where it left off
    metadata = tdlDatabase.appliedMetadata(entry)

    # Fields are in the order the ComicInfo schema lists them, empty ones are left out
    # The summary and genres from tapas fill in when there is no MangaUpdates metadata (or it has none)
    tapasSummary = entry.get('summary')
    tapasGenres = ', '.join(entry.get('genres') or [])

    fields = [('Title', title), ('Series', seriesName), ('Number', number)]
    if metadata is not None:
        fields += [('Summary', metadata['summary'] or tapasSummary), ('Notes', f'tapas-episode-id: {pageId}'), ('Year', metadata['year']),
                   ('Writer', ', '.join(metadata['writers']) or entry.get('author')), ('Penciller', ', '.join(metadata['artists'])),
                   ('Publisher', 'Tapas'), ('Genre', ', '.join(metadata['genres']) or tapasGenres), ('Tags', ', '.join(metadata['tags'])),
                   ('Web', metadata['url'])]
    else:
        fields += [('Summary', tapasSummary), ('Notes', f'tapas-episode-id: {pageId}'), ('Writer', entry.get('author')),
                   ('Publisher', 'Tapas'), ('Genre', tapasGenres)]
    fields += [('PageCount', pageCount), ('LanguageISO', 'en')]

    return ('<?xml version="1.0" encoding="utf-8"?>\n'
            '<ComicInfo xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
            + ''.join(f'  <{name}>{escape(str(value))}</{name}>\n' for name, value in fields if value not in (None, '')) +
            '</ComicInfo>\n')

def rewriteComicInfo(seriesPath, entry, getTitles):
    # Rebuild the ComicInfo.xml of every cbz in the series folder (after the metadata changed)
    seriesName = os.path.basename(seriesPath)[:os.path.basename(seriesPath).rindex(' [')]
    rewritten = 0

    for fileName in sorted(os.listdir(seriesPath)):
        comicInfoPath = os.path.join(seriesPath, fileName, 'ComicInfo.xml')
        if fileName.startswith('Ch') and os.path.isfile(comicInfoPath):
            # A chapter folder (folders format), its ComicInfo.xml can just be written over
            with open(comicInfoPath, encoding='utf-8') as file:
                comicInfo = ElementTree.fromstring(file.read())
            pageId = re.search(r'tapas-episode-id: (\d+)', comicInfo.findtext('Notes') or '')
            if pageId is None or comicInfo.findtext('Number') is None:
                continue

            title = getTitles().get(int(pageId.group(1)), comicInfo.findtext('Title'))
            with open(comicInfoPath, 'w', encoding='utf-8') as file:
                file.write(comicInfoXml(seriesName, comicInfo.findtext('Number'), title, pageId.group(1),
                                        comicInfo.findtext('PageCount'), entry))
            rewritten += 1
            continue

        if not fileName.endswith('.cbz'):
            continue

        cbzPath = os.path.join(seriesPath, fileName)
        partPath = cbzPath + '.part'
        with zipfile.ZipFile(cbzPath) as oldCbz:
            if 'ComicInfo.xml' not in oldCbz.namelist():
                continue

            # The chapter details come from the old ComicInfo.xml
            comicInfo = ElementTree.fromstring(oldCbz.read('ComicInfo.xml'))
            pageId = re.search(r'tapas-episode-id: (\d+)', comicInfo.findtext('Notes') or '')
            if pageId is None or comicInfo.findtext('Number') is None:
                continue

            pages = [name for name in oldCbz.namelist() if name != 'ComicInfo.xml']
            with zipfile.ZipFile(partPath, 'w', zipfile.ZIP_STORED) as newCbz:
                for name in pages:
                    newCbz.writestr(oldCbz.getinfo(name), oldCbz.read(name))
                # Also fixes titles that were taken from the file names before
                title = getTitles().get(int(pageId.group(1)), comicInfo.findtext('Title'))
                newCbz.writestr('ComicInfo.xml', comicInfoXml(seriesName, comicInfo.findtext('Number'), title,
                                                              pageId.group(1), len(pages), entry))

        with zipfile.ZipFile(partPath) as newCbz:
            if newCbz.testzip() is not None:
                print(f'Error: could not update {fileName}, keeping the old one')
                os.remove(partPath)
                continue

        os.replace(partPath, cbzPath)
        rewritten += 1

    if rewritten > 0:
        print(f'Updated the metadata of {rewritten} chapters')

def packageCbz(seriesPath, seriesName, pageId, chapter, entry, title):
    imgs = [chapter['imgs'][key] for key in sorted(chapter['imgs'])]
    cbzPath = os.path.join(seriesPath, chapterName(chapter) + '.cbz')
    partPath = cbzPath + '.part'

    # Images are already compressed, so just store them
    with zipfile.ZipFile(partPath, 'w', zipfile.ZIP_STORED) as cbz:
        for pageNo, (order, imgPath, ext) in enumerate(imgs):
            cbz.write(imgPath, '{}.{}'.format(str(pageNo + 1).zfill(max(3, len(str(len(imgs))))), ext))
        cbz.writestr('ComicInfo.xml', comicInfoXml(seriesName, chapter['pageNo'] + 1, title, pageId, len(imgs), entry))

    # Only remove the images once the cbz is known to be good
    with zipfile.ZipFile(partPath) as cbz:
        if cbz.testzip() is not None:
            print(f'Error: {chapterName(chapter)}.cbz is broken, keeping the images')
            os.remove(partPath)
            return False

    os.replace(partPath, cbzPath)
    removeChapterSource(chapter)

    return True

def packageFolder(seriesPath, seriesName, pageId, chapter, entry, title):
    # Same layout as inside a cbz: '001.ext' images plus ComicInfo.xml
    # (The ComicInfo.xml also keeps the page id, so the helper can find where it left off)
    imgs = [chapter['imgs'][key] for key in sorted(chapter['imgs'])]
    folderPath = os.path.join(seriesPath, chapterName(chapter))
    os.makedirs(folderPath, exist_ok=True)

    for pageNo, (order, imgPath, ext) in enumerate(imgs):
        os.replace(imgPath, os.path.join(folderPath, '{}.{}'.format(str(pageNo + 1).zfill(max(3, len(str(len(imgs))))), ext)))
    with open(os.path.join(folderPath, 'ComicInfo.xml'), 'w', encoding='utf-8') as file:
        file.write(comicInfoXml(seriesName, chapter['pageNo'] + 1, title, pageId, len(imgs), entry))

    if chapter['folder'] is not None:
        shutil.rmtree(chapter['folder'])

    return True

def packageSeries(seriesPath, entry, outputFormat, getTitles):
    # Package all loose images in the series folder, returns the id of the last packaged page
    seriesName = os.path.basename(seriesPath)[:os.path.basename(seriesPath).rindex(' [')]
    chapters = getChapters(seriesPath)

    lastPageId = None
    for pageId, chapter in sorted(chapters.items(), key=lambda item: item[1]['pageNo']):
        # The file name keeps the cleaned up title, ComicInfo.xml gets the real one
        packageChapter = packageCbz if outputFormat == 'cbz' else packageFolder
        packaged = packageChapter(seriesPath, seriesName, pageId, chapter, entry, getTitles().get(pageId, chapter['title']))

        if packaged:
            print(f'Packaged {chapterName(chapter)} ({len(chapter["imgs"])} images)')
            lastPageId = pageId

    return lastPageId

def findLastPageId(seriesPath):
    # Find the id of the newest page already packaged (for folders made before the database knew it)
    pageIds = []
    for fileName in os.listdir(seriesPath):
        filePath = os.path.join(seriesPath, fileName)
        if fileName.endswith('.cbz'):
            with zipfile.ZipFile(filePath) as cbz:
                if 'ComicInfo.xml' in cbz.namelist():
                    match = re.search(r'tapas-episode-id: (\d+)', cbz.read('ComicInfo.xml').decode('utf-8'))
                    if match:
                        pageIds.append(int(match.group(1)))
        elif os.path.isdir(filePath) and fileName.startswith('Ch'):
            comicInfoPath = os.path.join(filePath, 'ComicInfo.xml')
            if os.path.isfile(comicInfoPath):
                with open(comicInfoPath, encoding='utf-8') as file:
                    match = re.search(r'tapas-episode-id: (\d+)', file.read())
                if match:
                    pageIds.append(int(match.group(1)))
                continue

            # Folders made before they got a ComicInfo.xml still have the page id in the image names
            for imageName in os.listdir(filePath):
                match = imageNamePattern.match(imageName)
                if match:
                    pageIds.append(int(match.group(5)))

    return max(pageIds) if pageIds else None

def countChapters(seriesPath):
    return len([fileName for fileName in os.listdir(seriesPath)
                if fileName.startswith('Ch') and (fileName.endswith('.cbz') or os.path.isdir(os.path.join(seriesPath, fileName)))])

def updateEntryFromFolder(entry, seriesPath, outputFormat, getTitles):
    # Package whatever is in the folder and update the entry to match
    lastPageId = packageSeries(seriesPath, entry, outputFormat, getTitles)
    if lastPageId is None and entry['lastEpisodeId'] is None:
        lastPageId = findLastPageId(seriesPath)

    tdlDatabase.updateEntry(entry, lastEpisodeId=lastPageId if lastPageId is not None else entry['lastEpisodeId'],
                            chapterCount=countChapters(seriesPath), type='comic')

# --------------- ----------------- ---------------
# --------------- PACKAGING ACTIONS ---------------

def makeSession(config, dataDir):
    # A requests session set up the same way as in tapas-dl
    session = requests.Session()
    session.headers.update({'user-agent': 'tapas-dl'})
    if config['useCookies']:
        session.cookies = http.cookiejar.MozillaCookieJar()
        session.cookies.load(resolvePath(config['cookieTxtLocation'], dataDir), ignore_discard=True, ignore_expires=True)

    return session

def getSeriesInfo(session, url):
    # Get the title, creators, summary and genres of a series from its info page ({url}/info)
    # Returns {'title', 'author', 'summary', 'genres'}
    infoPage = pq(session.get(url + '/info').text)
    title = infoPage('.section__top .title').eq(0).text()
    authors = list(dict.fromkeys(pq(name).text() for name in infoPage('.creator__item')))
    summary = infoPage('.description__body').eq(0).text()
    genres = [pq(genre).text() for genre in infoPage('.detail-row__body--genre .genre-item') if pq(genre).text()]

    # If the info page changed, fall back to how the title and creators were found before:
    # the series page, or the first episode (when logged in, the series page shows the episode you are up to,
    # which has no creator section if it is locked)
    if authors == [] or not title:
        titleSelector = '.center-info__title'
        authorSelector = 'div.viewer-section.viewer-section--episode a.name'
        page = pq(session.get(url).text)
        title = title or page(titleSelector).eq(0).text()
        authors = authors or [pq(name).text() for name in page(authorSelector)]

        seriesId = page('.subscribe-btn').attr('data-id')
        if (authors == [] or not title) and seriesId is not None:
            episodes = session.get(f'https://tapas.io/series/{seriesId}/episodes?page=1&sort=OLDEST&max_limit=20').json()['data']['episodes']
            if episodes != []:
                episodePage = pq(session.get(f'https://tapas.io/episode/{episodes[0]["id"]}').text)
                title = title or episodePage(titleSelector).eq(0).text()
                authors = authors or [pq(name).text() for name in episodePage(authorSelector)]

    return {'title': title or None, 'author': ', '.join(author for author in authors if author) or None,
            'summary': summary or None, 'genres': genres}

def getEpisodes(session, url):
    # All episodes of a series from the tapas episode list (same paging as tapas-dl), None if the series isn't found
    seriesId = pq(session.get(url).text)('.subscribe-btn').attr('data-id')
    if seriesId is None:
        return None

    episodes = []
    episodeListPage = 1
    while True:
        episodeList = session.get(f'https://tapas.io/series/{seriesId}/episodes?page={episodeListPage}&sort=OLDEST&max_limit=20').json()['data']
        episodes += episodeList['episodes']
        if not episodeList['pagination']['has_next']:
            break
        episodeListPage = episodeList['pagination']['page']

    return episodes

def episodeTitleGetter(entry, config, dataDir):
    # The titles in the image names are missing the characters windows doesn't allow ('?' etc.)
    # So ComicInfo.xml gets the real titles from the episode list, which is only loaded once and only when needed
    episodeTitles = {}

    def getTitles():
        if episodeTitles == {}:
            try:
                episodes = getEpisodes(makeSession(config, dataDir), entry['url']) or []
                episodeTitles.update({episode['id']: episode['title'] for episode in episodes})
            except (requests.RequestException, ValueError, KeyError) as e:
                print(f'Could not load the episode titles ({e}), using the ones from the file names')
        return episodeTitles

    return getTitles

def fillSeriesInfo(entry, config, dataDir):
    # Only look the series info up once, it is saved in the database after that
    # (Entries from before the summary was fetched get looked up once more)
    # Returns True if the info changed, so the ComicInfo.xml files can be updated
    if entry.get('author') is not None and 'summary' in entry:
        return False

    try:
        info = getSeriesInfo(makeSession(config, dataDir), entry['url'])
    except (requests.RequestException, ValueError, KeyError) as e:
        print(f'Could not load the series info ({e}), trying again next time')
        return False

    tdlDatabase.updateEntry(entry, name=info['title'] or entry['name'], author=info['author'] or entry.get('author'),
                            summary=info['summary'], genres=info['genres'])

    return True

# --------------- METADATA ACTIONS ---------------
# All functions that get the metadata of a series
# from mangaupdates (through tdl-metadata.py)
# --------------- ---------------- ---------------
def isInteractive():
    # Only ask questions when someone is there to answer them
    # TDL_FORCE_PROMPT lets the prompts be tested with piped input
    return sys.stdin.isatty() or os.environ.get('TDL_FORCE_PROMPT') == '1'

def needsMetadata(entry):
    metadata = entry.get('metadata')
    return metadata is None or (metadata['confidence'] == 'pending' and isInteractive())

def fetchById(ref):
    # Get the metadata of the series with this 7 character id / url
    return tdlMetadata.toMetadata(tdlMetadata.getSeries(tdlMetadata.parseSeriesRef(ref)))

def askAboutMatch(entry, result):
    # Ask if a low confidence match is the right one, returns True if the metadata in the cbz files should change
    # (also when metadata that was applied before gets dropped, so the cbz files go back to the info from tapas)
    wasApplied = tdlDatabase.appliedMetadata(entry) is not None

    def leavePending():
        tdlDatabase.setMetadata(entry, result['match'], 'pending', result['score'], result['reasons'])
        print(f'Metadata: not sure about the match, run: tdl-helper.py metadata "{entry["name"]}"')
        return wasApplied

    if not isInteractive():
        return leavePending()

    try:
        if result['match'] is not None:
            print(f'Best guess for {entry["name"]}: {tdlMetadata.describeMatch(result["match"])}')
            question = 'Is this the right series? [y]es / [n]o, I\'ll give the 7-character id / [s]kip, don\'t fetch metadata: '
        else:
            print(f'Could not find {entry["name"]} on MangaUpdates')
            question = '[n] I\'ll give the 7-character id / [s]kip, don\'t fetch metadata: '

        while True:
            answer = input(question).strip().lower()
            if answer in ('y', 'yes') and result['match'] is not None:
                tdlDatabase.setMetadata(entry, result['match'], 'confirmed', result['score'], result['reasons'])
                return True
            if answer in ('s', 'skip'):
                tdlDatabase.setMetadata(entry, None, 'skipped')
                print('Not fetching metadata for this series, using the info from tapas')
                return wasApplied
            if answer in ('n', 'no'):
                break

        while True:
            ref = input('MangaUpdates 7-character id or url (mangaupdates.com/series/<id>/...): ').strip()
            try:
                match = fetchById(ref)
            except (ValueError, requests.HTTPError) as e:
                print(f'Could not get that series ({e}), try again')
                continue

            print(f'Using {tdlMetadata.describeMatch(match)}')
            tdlDatabase.setMetadata(entry, match, 'manual')
            return True
    except EOFError:
        # The input ran out (e.g. on Windows, where a null stdin still counts as a terminal), ask again next time
        print()
        return leavePending()

def updateMetadata(entry):
    # Look the series up on mangaupdates, returns True if the metadata in the cbz files should change
    try:
        result = tdlMetadata.findMetadata(entry['name'], entry.get('author'), entry['urlName'], entry['type'] == 'novel')
    except (requests.RequestException, ValueError) as e:
        print(f'Metadata: lookup failed ({e}), trying again next time')
        return False

    print('Metadata: ' + tdlMetadata.describeResult(result))
    if result['confidence'] in ('high', 'medium'):
        tdlDatabase.setMetadata(entry, result['match'], result['confidence'], result['score'], result['reasons'])
        return True

    return askAboutMatch(entry, result)

# --------------- ---------------- ---------------
# --------------- METADATA ACTIONS ---------------

def downloadSeries(entry, database, config, dataDir, outputFormat):
    # Download the new pages of a series and package them
    outputDir = getOutputDir(config, dataDir)
    startTime = datetime.now().timestamp()

    infoChanged = fillSeriesInfo(entry, config, dataDir)
    # (Both always run, a new summary also needs the ComicInfo.xml files updated)
    metadataChanged = (needsMetadata(entry) and updateMetadata(entry)) or infoChanged
    getTitles = episodeTitleGetter(entry, config, dataDir)

    # Package anything left behind by a run that didn't finish, so the after id is right
    seriesPath = findSeriesFolder(outputDir, entry['urlName'])
    if seriesPath is not None:
        if metadataChanged:
            rewriteComicInfo(seriesPath, entry, getTitles)
        updateEntryFromFolder(entry, seriesPath, outputFormat, getTitles)

    succeeded = callScript(loadCommand(entry['url'], config, dataDir, entry['lastEpisodeId']), dataDir)

    seriesPath = findSeriesFolder(outputDir, entry['urlName'])
    if seriesPath is not None:
        updateEntryFromFolder(entry, seriesPath, outputFormat, getTitles)
    elif succeeded and any(fileName.endswith('.epub') and os.path.getmtime(os.path.join(outputDir, fileName)) >= startTime
                           for fileName in os.listdir(outputDir)):
        # tapas-dl turns novels into an epub and removes the folder
        tdlDatabase.markAsNovel(database, entry)

    tdlDatabase.updateEntry(entry, lastCheckedDate=datetime.now().isoformat())

    return succeeded

def checkForUpdates(database = {}, config = {}, dataDir = scriptDir, outputFormat = 'cbz', databaseJsonPath = 'database.json', force = False):
    # Download the updates for everything in the database (once every 24 hours, unless forced)
    if database != {} and config != {}:
        if not force and database['updateCheckedDate'] is not None \
                and datetime.now() - datetime.fromisoformat(database['updateCheckedDate']) < timedelta(hours=24):
            nextUpdate = datetime.fromisoformat(database['updateCheckedDate']) + timedelta(hours=24)
            print(f'Already updated in the last 24 hours, next update after {nextUpdate:%Y-%m-%d %H:%M} (use --force to update anyway)')
            return

        for comic in list(database['comics']):
            print(f'\nChecking updates for {comic["name"]}')
            downloadSeries(comic, database, config, dataDir, outputFormat)
            tdlDatabase.savedatabase(database, databaseJsonPath)

        for novel in list(database['novels']):
            print(f'\nChecking updates for {novel["name"]}')
            downloadSeries(novel, database, config, dataDir, outputFormat)
            tdlDatabase.savedatabase(database, databaseJsonPath)

        database['updateCheckedDate'] = datetime.now().isoformat()
        tdlDatabase.savedatabase(database, databaseJsonPath)

def checkWithoutDownloading(database, config, dataDir):
    # Count the new pages of every series straight from the tapas episode list, without downloading anything
    session = makeSession(config, dataDir)

    for entry in tdlDatabase.allEntries(database):
        episodes = getEpisodes(session, entry['url'])
        if episodes is None:
            print(f'{entry["name"]}: series not found')
            continue

        if entry['lastEpisodeId'] is not None:
            episodeIds = [episode['id'] for episode in episodes]
            if entry['lastEpisodeId'] in episodeIds:
                episodes = episodes[episodeIds.index(entry['lastEpisodeId']) + 1:]
            else:
                episodes = [episode for episode in episodes if episode['id'] > entry['lastEpisodeId']]

        accessible = [episode for episode in episodes if (episode['free'] or episode['unlocked']) and not episode.get('scheduled', False)]
        print(f'{entry["name"]}: {len(accessible)} new, {len(episodes) - len(accessible)} locked or unreleased')

def readLinksFile(linksPath):
    # One url or url name per line, blank lines and lines starting with '#' are skipped
    with open(linksPath) as file:
        return [line.strip() for line in file if line.strip() != '' and not line.strip().startswith('#')]


parser = argparse.ArgumentParser(description='Helper for tapas-dl.py: keeps track of series and packages comics as cbz files (one per chapter).')
parser.add_argument('--format', choices=['cbz', 'folders'], default=None, dest='outputFormat',
                    help='How comic chapters are saved, overrides outputFormat in the config for this run.')
parser.add_argument('--data-dir', type=str, default=scriptDir, dest='dataDir', metavar='PATH',
                    help='Folder holding config.json and database.json (default: the script folder).\nRelative paths in the config are relative to it.')
subparsers = parser.add_subparsers(dest='command')

addParser = subparsers.add_parser('add', help='Track series and download them.')
addParser.add_argument('url', metavar='URL/name', type=str, nargs='*', help='URL or URL name of the series.')
addParser.add_argument('-i', '--input-file', type=str, dest='inputFile', metavar='PATH', help='File with one URL/name per line.')
addParser.add_argument('--no-download', action='store_true', dest='noDownload', help='Only add them to the database.')

updateParser = subparsers.add_parser('update', help='Download new chapters of all tracked series.')
updateParser.add_argument('-f', '--force', action='store_true', help='Update even if it already ran in the last 24 hours.')

subparsers.add_parser('check', help='Show how many new chapters there are, without downloading.')
subparsers.add_parser('list', help='List the tracked series (python tdl-database.py lets you browse them).')

showParser = subparsers.add_parser('show', help='Show the details of tracked series.')
showParser.add_argument('search', metavar='URL/name', type=str, nargs='+')
showParser.add_argument('-m', '--metadata', action='store_true', help='Also show the mangaupdates metadata.')

metadataParser = subparsers.add_parser('metadata', help='Get the metadata of tracked series from mangaupdates.com.\nBy default only series without metadata yet (or with an unanswered question) are looked up.',
                                       formatter_class=argparse.RawTextHelpFormatter)
metadataParser.add_argument('search', metavar='URL/name', type=str, nargs='*', help='Series to look up (default: all tracked series).')
metadataParser.add_argument('--refresh', action='store_true', help='Look the metadata up again, even if it was found or skipped before.')
metadataParser.add_argument('--id', type=str, default=None, dest='seriesRef', metavar='ID/URL',
                            help='Use this mangaupdates series (7-character id, e.g. gzipquz, or url) for the given series.')
metadataParser.add_argument('--skip', action='store_true', help='Don\'t fetch metadata for the given series.')

removeParser = subparsers.add_parser('remove', help='Stop tracking a series (downloaded files are kept).')
removeParser.add_argument('search', metavar='URL/name', type=str, nargs='+')

args = parser.parse_args()

dataDir = os.path.abspath(args.dataDir)
databaseJsonPath = os.path.join(dataDir, 'database.json')
configJsonPath = os.path.join(dataDir, 'config.json')

config = loadConfig(configJsonPath)
database = tdlDatabase.loadDatabase(databaseJsonPath)
outputFormat = args.outputFormat or config['outputFormat']

if config['changeOutput']:
    os.makedirs(getOutputDir(config, dataDir), exist_ok=True)

if args.command == 'add':
    urls = args.url + (readLinksFile(args.inputFile) if args.inputFile else [])
    if urls == []:
        addParser.error('give at least one URL/name or an input file')

    for url in urls:
        entry = tdlDatabase.addEntry(database, url)
        tdlDatabase.savedatabase(database, databaseJsonPath)

        if not args.noDownload:
            print(f'\nDownloading {entry["name"]}')
            downloadSeries(entry, database, config, dataDir, outputFormat)
            tdlDatabase.savedatabase(database, databaseJsonPath)

elif args.command == 'update':
    checkForUpdates(database, config, dataDir, outputFormat, databaseJsonPath, args.force)

elif args.command == 'check':
    checkWithoutDownloading(database, config, dataDir)

elif args.command == 'list':
    tdlDatabase.printSeriesTable(tdlDatabase.allEntries(database))

elif args.command == 'show':
    for search in args.search:
        entry = tdlDatabase.findEntry(database, search)
        if entry is None:
            print(f'Not tracking "{search}"')
            continue

        tdlDatabase.printSeriesDetails(entry)
        if args.metadata:
            tdlDatabase.printMetadata(entry)

elif args.command == 'metadata':
    if args.search != []:
        entries = []
        for search in args.search:
            entry = tdlDatabase.findEntry(database, search)
            if entry is None:
                print(f'Not tracking "{search}"')
            else:
                entries.append(entry)
    else:
        entries = tdlDatabase.allEntries(database)

    if args.seriesRef is not None and len(entries) != 1:
        metadataParser.error('--id needs exactly one tracked series')
    if args.skip and args.search == []:
        metadataParser.error('--skip needs the series to skip')

    for entry in entries:
        metadataChanged = False
        if args.skip:
            # The cbz files fall back to the info from tapas, so make sure it is there
            infoChanged = fillSeriesInfo(entry, config, dataDir)
            metadataChanged = tdlDatabase.appliedMetadata(entry) is not None or infoChanged
            tdlDatabase.setMetadata(entry, None, 'skipped')
            print(f'Not fetching metadata for {entry["name"]}, using the info from tapas')
        elif args.seriesRef is not None:
            try:
                match = fetchById(args.seriesRef)
            except (ValueError, requests.HTTPError) as e:
                metadataParser.error(f'could not get that series ({e})')
            print(f'{entry["name"]}: using {tdlMetadata.describeMatch(match)}')
            tdlDatabase.setMetadata(entry, match, 'manual')
            metadataChanged = True
        elif args.refresh or entry.get('metadata') is None or entry['metadata']['confidence'] == 'pending':
            print(f'\nLooking up {entry["name"]}')
            infoChanged = fillSeriesInfo(entry, config, dataDir)
            metadataChanged = updateMetadata(entry) or infoChanged
        else:
            print(f'{entry["name"]}: already {entry["metadata"]["confidence"]} (use --refresh to look it up again)')

        seriesPath = findSeriesFolder(getOutputDir(config, dataDir), entry['urlName'])
        if metadataChanged and seriesPath is not None:
            rewriteComicInfo(seriesPath, entry, episodeTitleGetter(entry, config, dataDir))
        tdlDatabase.savedatabase(database, databaseJsonPath)

elif args.command == 'remove':
    for search in args.search:
        entry = tdlDatabase.removeEntry(database, search)
        print(f'Removed {entry["name"]}' if entry is not None else f'Not tracking "{search}"')
    tdlDatabase.savedatabase(database, databaseJsonPath)

else:
    parser.print_help()
