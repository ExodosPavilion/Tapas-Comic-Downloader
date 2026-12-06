#!/bin/env python3
from pyquery import PyQuery as pq
from pathlib import Path
from tqdm import tqdm
from urllib.parse import urlparse
import os
import shutil
import argparse
import re
import requests
import http.cookiejar
import sys
import json
import time


def lead0(num, max):
    return str(num).zfill(len(str(max)))


def urlExt(url):
    # Image urls now carry a signed token query (with '*' in it), so only look at the path
    return urlparse(url).path[urlparse(url).path.rindex('.') + 1:]


def terminal_size():
    # Works on windows too (the old fcntl way fell back to 200 columns there, which made every line wrap)
    size = shutil.get_terminal_size()
    return size.columns, size.lines


def printLine(msg='', noNewLine=False):
    # One less than the width, so the padding never wraps onto a new line
    terminalWidth = terminal_size()[0]
    spaces = max(0, terminalWidth - len(msg) - 1)

    if noNewLine and not args.verbose:
        print(msg + (' ' * spaces), end='\r')
    else:
        # tqdm.write prints above any progress bars instead of breaking them
        tqdm.write(msg + (' ' * spaces))


def check_path(path, slash=True, fat=False):
    evil_chars = []
    if slash:
        evil_chars.append('/')
    if fat:
        evil_chars += ['?', '<', '>', '\\', ':', '*', '|', '"', '^']
    return ''.join([char for char in path if char not in evil_chars])


lastRequestTime = 0

def getWithRetry(url, delay=0, retryWaits=(60, 120, 300)):
    # Tapas blocks everything (403/429) for a while when it gets too many requests too fast
    # So space the requests out and wait a bit longer each time it blocks us
    global lastRequestTime

    for retryCount in range(len(retryWaits) + 1):
        if retryCount > 0:
            printLine('Tapas is blocking requests ({}), waiting {} seconds before trying again...'.format(response.status_code, retryWaits[retryCount - 1]))
            time.sleep(retryWaits[retryCount - 1])

        time.sleep(max(0, lastRequestTime + delay - time.time()))
        lastRequestTime = time.time()
        response = s.get(url)
        if response.status_code not in (403, 429):
            break

    return response


def loadDatabase(databaseJsonPath = 'database.json'):
    database = {}

    if os.path.isfile(databaseJsonPath):
        with open(databaseJsonPath, 'r') as file:
            database = json.load(file)
    else:
        sys.exit(1)

    return database

def savedatabase(database, databaseJsonPath = 'database.json'):
    # Save the database data
    with open(databaseJsonPath, 'w') as file:
        json.dump(database, file, indent=4)


# parse input and settup help
parser = argparse.ArgumentParser(description='Downloads Comics from \'https://tapas.io\'.\nIf folder of downloaded comic is found, it will only update (can be disabled with -f/--force).', formatter_class=argparse.RawTextHelpFormatter)
parser.add_argument('url', metavar='URL/name', type=str, nargs='+',
                    help='URL or URL name to comic\nGo to the comic you want to download (any page)\nRightclick on the comic name in the upper left corner and select "Copy linkaddress" (Or similar) or just use the name behind series in the url\nExamples: https://tapas.io/series/Erma, RavenWolf, ...')
parser.add_argument('-f', '--force', action="store_true", help='Disables updater.')
parser.add_argument('-v', '--verbose', action="store_true", help='Enables verbose mode.')
parser.add_argument('-r', '--restrict-characters', action="store_true", help='Removes \'? < > \\ : * | " ^\' from file names')
parser.add_argument('-c', '--cookies', type=str, nargs='?', default="", dest='cookies', metavar='PATH',
                    help='Optional cookies.txt file to load, can be used to allow the script to "log in" and circumvent age verification.')
parser.add_argument('-o', '--output-dir', type=str, nargs='?', default="", dest='baseDir', metavar='PATH',
                    help='Output directory where comics should be placed.\nIf left blank, the script folder will be used.')
parser.add_argument('-e', '--extra', action="store_true", help='Lets this script know that the helper script (tdl-helper.py) will be affecting it.')
parser.add_argument('-a', '--after-id', type=int, default=None, dest='afterId', metavar='ID',
                    help='Only download pages after the page with this id.\nUsed by the helper script, since its cbz files don\'t carry the page id in their name.')

parser.add_argument('-d', '--delay', type=float, default=3, metavar='SECONDS',
                    help='Seconds between page requests (default: 3).\nTapas blocks you for a while if the requests come too fast.')

args = parser.parse_args()

# Windows doesn't allow these characters in file names at all
restrictCharacters = args.restrict_characters or os.name == 'nt'

# Set when a page couldn't be downloaded, the next run continues from there
downloadIncomplete = False

database = {}

s = requests.Session()
s.headers.update({'user-agent': 'tapas-dl'})
if args.cookies:
    s.cookies = http.cookiejar.MozillaCookieJar()
    s.cookies.load(args.cookies, ignore_discard=True, ignore_expires=True)
# FIXME Those cookies should be set, but no idea how...
#s.cookies.update({'birthDate': '1901-01-01'})
#s.cookies.update({'adjustedBirthDate': '1901-01-01'})

if args.extra:
    helperScriptActive = True
else:
    helperScriptActive = False

if helperScriptActive:
    database = loadDatabase()

basePath = ""
if (args.baseDir):
    basePath = Path(args.baseDir)

for urlCount, url in enumerate(args.url):
    # check url/name
    # (Links without the https:// work too)
    if re.match(r'^(https?://)?(www\.)?tapas\.io/series/.+$', url, re.IGNORECASE):
        url = url.split('?')[0].rstrip('/')
        urlName = url[url.rindex('/') + 1:]
    else:
        urlName = url

    printLine('Loading ' + urlName + '...', True)

    # Get comic start page and test if comic exsists
    pageReqest = getWithRetry('https://tapas.io/series/' + urlName, args.delay)

    if pageReqest.status_code != 200:
        printLine('Error: Comic "{}" not found\n'.format(urlName))
        break

    page = pq(pageReqest.text)

    name = page('.center-info__title.center-info__title--small').text()

    author = page('div.viewer-section.viewer-section--episode a.name').text()

    seriesId = page('.subscribe-btn').attr('data-id')

    if len(page('.row-item--info > img')) > 0:
        headerSrc = page('.row-item--info > img').attr('src')
    else:
        headerSrc = None

    data = []
    # Tapas now limits max_limit to 20, so go through the episode list page by page
    episodeListPage = 1
    while True:
        episodeList = getWithRetry(f'https://tapas.io/series/{seriesId}/episodes?page={episodeListPage}&sort=OLDEST&max_limit=20', args.delay).json()['data']
        for episode in episodeList['episodes']:
            # Locked pages (not free and not unlocked with the cookies) have no images to download
            data.append({'id': episode['id'], 'title': episode['title'],
                         'accessible': (episode['free'] or episode['unlocked']) and not episode.get('scheduled', False)})
        if not episodeList['pagination']['has_next']:
            break
        episodeListPage = episodeList['pagination']['page']

    printLine('{} [{}] ({} pages):'.format(name, urlName, len(data)))

    # Check if folder exsists, if not create it
    printLine('Checking folder...', True)
    # If the user specified a base output directory, prepend that on our folder
    savePath = check_path('{} [{}]'.format(name, urlName), fat=restrictCharacters)
    if (basePath != ""):
        savePath = os.path.join(basePath, savePath)
        printLine('Full path is: ' + str(savePath))
    if os.path.isdir(savePath) and not args.force:
        printLine('Found directory, only updating (use -f/--force to disable)')

        lastPageId = None
        if args.afterId is not None:
            # The helper script keeps track of where we left off
            lastPageId = args.afterId
        else:
            # The chapter folders carry the page id (after the '#'), page ids grow over time
            # (Downloads from before the chapter folders have it at the end of every image name instead)
            pageIds = []
            for fileInDir in os.scandir(savePath):
                match = re.search(r'#(\d+)$', fileInDir.name) if fileInDir.is_dir() else re.search(r'#(\d+)\.[^.]+$', fileInDir.name)
                if match:
                    pageIds.append(int(match.group(1)))
            if pageIds:
                lastPageId = max(pageIds)

        if lastPageId is not None:
            # Find the index after the last downloaded page
            # If that page is gone from the list, skip every page with a smaller id instead
            pageOffset = next((i + 1 for i, page in enumerate(data) if page['id'] == lastPageId),
                              len([page for page in data if page['id'] <= lastPageId]))

            # Tuncate the data such that it starts from the pageOffset index
            data = data[pageOffset:]
        else:
            pageOffset = 0
    else:
        if not os.path.isdir(savePath):
            os.mkdir(savePath)
            printLine('Creating folder...', True)

        pageOffset = 0

    if helperScriptActive and args.verbose:
        printLine('~~Extra output~~ pageOffset: {}, Length of Data: {}'.format(pageOffset, len(data)))

    # Remove chapters left half downloaded by a run that didn't finish
    for fileInDir in os.scandir(savePath):
        if fileInDir.name.endswith('.part'):
            if fileInDir.is_dir():
                shutil.rmtree(fileInDir.path)
            else:
                os.remove(fileInDir.path)

    # Download header
    # Check if the header already exists in the dir
    if True not in [file.name.startswith('-1 - header.') for file in os.scandir(savePath)]:
        printLine('Downloading header...', True)

        # Check if/Ensure the page has a header to retrive
        if headerSrc is not None:
            with open(os.path.join(savePath, '-1 - header.{}'.format(urlExt(headerSrc))), 'wb') as f:
                f.write(s.get(headerSrc).content)

            printLine('Downloaded header')
        else:
            printLine('Header not found')

    # Check if truncating the data made the list empty
    if len(data) <= 0:
        print('Nothing todo: No pages found or all already downloaded\n')
        continue

    # Check if the remaining data is only locked pages
    accessiblePages = [pageData for pageData in data if pageData['accessible']]
    if len(accessiblePages) <= 0:
        print('Nothing todo: Only locked or unreleased content left\n')
        continue

    firstPageHtml = pq(getWithRetry(f'https://tapas.io/episode/{accessiblePages[0]["id"]}', args.delay).content)

    # Check if the remaing data is simply for content that is coming soon
    if len(firstPageHtml('h1:contains("Coming Soon!")')) > 0:
        print('Nothing todo: Only unreleased content left\n')
        continue

    # Check if series is comic or novel
    # (Uses the first accessible page, a locked page has no images and would look like a novel)
    if len(firstPageHtml('.content__img.js-lazy')) > 0:
        printLine('Detected comic')
        # Every chapter gets its own folder, its images are downloaded right after its page is loaded
        # (The image links expire after about an hour, so collecting all of them first breaks long series)
        imgCount = 0
        chapterCount = 0
        lockedCount = 0
        accessibleCount = len([pageData for pageData in data if pageData['accessible']])
        # Progress bars only show up in a terminal (not when the output is piped somewhere)
        seriesBar = tqdm(total=accessibleCount, desc='Downloading', unit='ch', dynamic_ncols=True, disable=None)
        for pageCount, pageData in enumerate(data):

            # Locked pages have nothing to download, so don't request them
            if not pageData['accessible']:
                lockedCount += 1
                continue

            # Test whether the page we have in mind is reachable
            pageReqest = getWithRetry(f'https://tapas.io/episode/{pageData["id"]}', args.delay)
            if pageReqest.status_code != 200:
                # Stop here, so no page after this one gets downloaded before it
                # (the next run continues from this page)
                printLine('Error: "{}" page {}/{} could not be loaded ({}), stopping here. Run again later to continue.'.format(urlName, pageCount + pageOffset, len(data) + pageOffset, pageReqest.status_code))
                downloadIncomplete = True
                break

            # The page title comes from the episode list
            imgs = [pq(img).attr('data-src') for img in pq(pageReqest.content)('.content__img')]
            if imgs == []:
                seriesBar.update(1)
                continue

            chapterCount += 1
            chapterBar = tqdm(total=len(imgs), desc='Ch{}'.format(str(pageCount + pageOffset + 1).zfill(3)), unit='img',
                              dynamic_ncols=True, leave=False, position=1, disable=None)

            # The chapter is downloaded into a .part folder that only gets its real name once it is complete,
            # so a chapter is never left half there
            chapterPath = os.path.join(savePath, check_path('{} - {} - #{}'.format(lead0(pageCount + pageOffset, len(data) + pageOffset), pageData['title'], pageData['id']),
                                                            fat=restrictCharacters))
            os.makedirs(chapterPath + '.part', exist_ok=True)
            pageComplete = True
            for imgOfPageCount in range(len(imgs)):
                # An expired image link also gets a 403, so don't wait like for blocking on the first try
                imgReqest = getWithRetry(imgs[imgOfPageCount], retryWaits=())

                if imgReqest.status_code != 200:
                    # The image links expire after a while, so get fresh ones from the page and try once more
                    imgs = [pq(img).attr('data-src') for img in pq(getWithRetry(f'https://tapas.io/episode/{pageData["id"]}', args.delay).content)('.content__img')]
                    if imgOfPageCount < len(imgs):
                        imgReqest = getWithRetry(imgs[imgOfPageCount])

                if imgReqest.status_code != 200:
                    printLine('Error: image {}/{} of page {}/{} could not be downloaded ({}), stopping here. Run again later to continue.'.format(imgOfPageCount + 1, len(imgs), pageCount + pageOffset, len(data) + pageOffset, imgReqest.status_code))
                    pageComplete = False
                    break

                imgPath = os.path.join(chapterPath + '.part', '{}.{}'.format(str(imgOfPageCount + 1).zfill(max(3, len(str(len(imgs))))), urlExt(imgs[imgOfPageCount])))
                with open(imgPath, 'wb') as f:
                    f.write(imgReqest.content)

                chapterBar.update(1)

            chapterBar.close()

            if not pageComplete:
                # Throw the half downloaded chapter away, the next run continues from this page
                shutil.rmtree(chapterPath + '.part')
                chapterCount -= 1
                downloadIncomplete = True
                break

            # Replaces a folder left by an earlier forced download of the same page
            if os.path.isdir(chapterPath):
                shutil.rmtree(chapterPath)
            os.replace(chapterPath + '.part', chapterPath)
            imgCount += len(imgs)

            seriesBar.set_postfix_str('{} imgs'.format(imgCount), refresh=False)
            seriesBar.update(1)
            if helperScriptActive and args.verbose:
                printLine('~~Extra output~~ page {}/{}: {} images, imgCount: {}, pageCount: {}, pageOffset: {}'.format(pageCount + pageOffset, len(data) + pageOffset, len(imgs), imgCount, pageCount, pageOffset))
        seriesBar.close()

        if chapterCount > 0 or downloadIncomplete:
            printLine('Downloaded {} images in {} chapter{}{}'.format(imgCount, chapterCount, '' if chapterCount == 1 else 's',' ({} locked pages skipped)'.format(lockedCount) if lockedCount > 0 else ''))
        else:
            printLine('Nothing to do')

        if urlCount + 1 != len(args.url):
            printLine()
    else:
        printLine('Detected novel')

        from ebooklib import epub

        # download/create epub
        book = epub.EpubBook()

        customCss = None

        # Add meta data
        book.set_identifier(urlName)
        book.set_title(name)
        book.set_language('en')

        book.add_author(author)

        header_name = os.path.join(savePath, list(filter(re.compile(r'.+header\..+').match, os.listdir(savePath)))[0])
        book.set_cover("cover.jpg", open(header_name, 'rb').read())

        book.toc = []
        book.spine = ['cover']

        # create about page
        chapter = epub.EpubHtml(title='about', file_name='about.xhtml')
        chapter.content = f'<h1>About</h1><p>Title: {name}</p><p>Author: {book.metadata["http://purl.org/dc/elements/1.1/"]["creator"][0][0]}</p><p>Source: <a href="{"https://tapas.io/series/" + urlName}">{"https://tapas.io/series/" + urlName}</a></p>'

        book.add_item(chapter)
        book.spine.append(chapter)

        # Append nav page
        book.spine.append('nav')

        # create chapters
        for pageCount, pageData in enumerate(data):
            printLine('Downloaded page {}/{}...'.format(pageCount + 1, len(data)), True)

            pagePq = pq(getWithRetry(f'https://tapas.io/episode/{pageData["id"]}', args.delay).content)
            pageTitle = pagePq('.viewer__header > .title').text()

            pageHtml = f'<h1>{pageTitle}</h1>'
            for p in pagePq('article.viewer__body > div.ep-epub-content p'):
                p = pq(p)
                if p.text() is not None:
                    pageHtml += '<p>' + p.text() + '</p>'

            chapter = epub.EpubHtml(title=pageTitle, file_name=str(pageData['id']) + '.xhtml')
            chapter.content = pageHtml

            book.add_item(chapter)

            # define Table Of Contents
            book.toc.append(epub.Link(str(pageData['id']) + '.xhtml', pageTitle, str(pageData['id'])))

            # basic spine
            book.spine.append(chapter)

        # add default NCX and Nav file
        book.add_item(epub.EpubNcx())
        book.add_item(epub.EpubNav())

        # add CSS
        style = ''
        nav_css = epub.EpubItem(uid="style_nav", file_name="style/nav.css", media_type="text/css", content=style)
        book.add_item(nav_css)

        # write to the file
        epub.write_epub(os.path.join(os.path.dirname(savePath), check_path(f'{name}.epub', fat=restrictCharacters)), book)

        # remove tmp folder
        for file in os.listdir(savePath):
            os.remove(os.path.join(savePath, file))
        os.removedirs(savePath)


# Exit code 3 lets the helper know not everything could be downloaded
if downloadIncomplete:
    sys.exit(3)

if helperScriptActive:
    sys.exit(0)