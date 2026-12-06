#!/bin/env python3

import argparse, json, re, sys, time
from difflib import SequenceMatcher
import requests

'''
Metadata script for the tapas-dl helper
Searches https://www.mangaupdates.com (through its public api) for a series and rates how sure it is about the match

Can be run on its own, or loaded by tdl-helper.py which calls findMetadata for every series it downloads
The confidence is based on:
 - The MangaUpdates entry linking to this exact tapas series (description or publisher notes)
 - The tapas title matching the main title or one of the alternative names
 - The tapas creator matching one of the authors/artists
 - Tapas being listed as a publisher
'''

apiUrl = 'https://api.mangaupdates.com/v1'
userAgent = 'tapas-dl helper (https://github.com/TilCreator/Tapas-Comic-Downloader)'

# Seconds between requests, to go easy on the api
requestDelay = 1
lastRequestTime = 0

# Score needed for each confidence level (the score is capped at 100)
highScore = 70
mediumScore = 40

# --------------- API ACTIONS ---------------
# All functions that talk to the
# MangaUpdates api
# --------------- ----------- ---------------
def apiRequest(method, path, body = None):
    global lastRequestTime

    waitTime = lastRequestTime + requestDelay - time.time()
    if waitTime > 0:
        time.sleep(waitTime)
    lastRequestTime = time.time()

    response = requests.request(method, apiUrl + path, json=body, headers={'user-agent': userAgent}, timeout=30)
    response.raise_for_status()

    return response.json()

def searchSeries(title, perPage = 10):
    return apiRequest('POST', '/series/search', {'search': title, 'perpage': perPage})['results']

def getSeries(seriesId):
    return apiRequest('GET', f'/series/{seriesId}')

# --------------- ----------- ---------------
# --------------- API ACTIONS ---------------

# --------------- ID ACTIONS ---------------
# MangaUpdates shows a 7 character id in its urls (mangaupdates.com/series/gzipquz/...)
# That id is just the numeric api id written in base 36
# --------------- ---------- ---------------
def toShortId(seriesId):
    digits = '0123456789abcdefghijklmnopqrstuvwxyz'
    shortId = ''
    while seriesId > 0:
        seriesId, digit = divmod(seriesId, 36)
        shortId = digits[digit] + shortId

    return shortId or '0'

def fromShortId(shortId):
    return int(shortId, 36)

def parseSeriesRef(ref):
    # Turn a 7 character id, a mangaupdates url or a numeric id into the numeric api id
    ref = ref.strip()
    match = re.search(r'mangaupdates\.com/series/([0-9a-z]+)', ref, re.IGNORECASE)
    if match:
        return fromShortId(match.group(1).lower())
    if re.fullmatch(r'\d{9,}', ref):
        return int(ref)
    if re.fullmatch(r'[0-9a-z]{7}', ref, re.IGNORECASE):
        return fromShortId(ref.lower())

    raise ValueError(f'"{ref}" is not a MangaUpdates id or url')

# --------------- ---------- ---------------
# --------------- ID ACTIONS ---------------

# --------------- MATCHING ACTIONS ---------------
# All functions that decide how well a
# MangaUpdates entry matches a tapas series
# --------------- ---------------- ---------------
def normalize(text):
    # Lowercase and drop the punctuation, so "The Maid's Peace!" matches "the maids peace"
    # MangaUpdates also puts "(Novel)" after the titles of novels, which tapas doesn't
    text = re.sub(r'\s*\((light |web )?novel\)\s*$', '', (text or '').lower())
    return ' '.join(re.sub(r'[^a-z0-9 ]+', '', text.replace('-', ' ')).split())

def compact(text):
    # For names, where the spacing differs a lot ("Park Gwi-Ri" vs "Park Gwiri")
    return normalize(text).replace(' ', '')

def similarity(a, b):
    return SequenceMatcher(None, normalize(a), normalize(b)).ratio()

def isNovelType(seriesType):
    return (seriesType or '').lower() == 'novel'

def scoreSeries(details, title, author = None, tapasUrlName = None):
    # Score a full series record, returns (score, reasons)
    score = 0
    reasons = []

    if tapasUrlName:
        tapasLink = re.compile(r'tapas\.io/series/' + re.escape(tapasUrlName) + r'(?![\w-])', re.IGNORECASE)
        publisherNotes = ' '.join(publisher.get('notes') or '' for publisher in details.get('publishers') or [])
        if tapasLink.search(details.get('description') or '') or tapasLink.search(publisherNotes):
            score += 60
            reasons.append('links to this Tapas series')

    names = [details['title']] + [name['title'] for name in details.get('associated') or []]
    if normalize(title) in [normalize(name) for name in names]:
        score += 40
        reasons.append('exact title' if normalize(title) == normalize(details['title']) else 'exact alternative title')
    else:
        bestName = max(names, key=lambda name: similarity(title, name))
        if similarity(title, bestName) >= 0.9:
            score += 25
            reasons.append(f'similar title "{bestName}"')

    if author:
        tapasAuthors = [compact(name) for name in author.split(',') if compact(name)]
        for muAuthor in details.get('authors') or []:
            if compact(muAuthor['name']) in tapasAuthors:
                score += 30
                reasons.append(f'author {muAuthor["name"]}')
                break

    if any((publisher.get('publisher_name') or '').lower() == 'tapas' for publisher in details.get('publishers') or []):
        score += 10
        reasons.append('publisher Tapas')

    return min(score, 100), reasons

def confidenceFor(score):
    if score >= highScore:
        return 'high'
    if score >= mediumScore:
        return 'medium'
    return 'low'

def toMetadata(details):
    # Reduce a full series record to what ends up in the database and ComicInfo.xml
    description = details.get('description') or ''
    # Descriptions end with sections like "**Original Webtoon:**" full of links, only keep the text before them
    description = re.split(r'\n\s*\*\*[^*\n]+:\*\*', description)[0]
    description = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', description).replace('**', '')
    description = re.sub(r'\n{3,}', '\n\n', description).strip()

    categories = sorted(details.get('categories') or [], key=lambda category: category.get('votes') or 0, reverse=True)

    return {
        'seriesId': details['series_id'],
        'shortId': toShortId(details['series_id']),
        'url': details['url'],
        'title': details['title'],
        'type': details.get('type'),
        'altTitles': [name['title'] for name in details.get('associated') or []],
        'writers': [author['name'] for author in details.get('authors') or [] if author.get('type') == 'Author'],
        'artists': [author['name'] for author in details.get('authors') or [] if author.get('type') == 'Artist'],
        'genres': [genre['genre'] for genre in details.get('genres') or []],
        'tags': [category['category'] for category in categories[:15]],
        'year': details.get('year'),
        'status': (details.get('status') or '').split('\n')[0].strip(),
        'completed': details.get('completed'),
        'summary': description,
        'image': ((details.get('image') or {}).get('url') or {}).get('original')
    }

def findMetadata(title, author = None, tapasUrlName = None, isNovel = False, maxDetails = 3):
    # Search MangaUpdates for a tapas series and rate the best match
    # Returns {'match', 'confidence' (high/medium/low/none), 'score', 'reasons', 'candidates'}
    results = [result for result in searchSeries(title)
               if isNovelType(result['record'].get('type')) == isNovel]

    # Only fetch the full records of the candidates that look like they could be it
    plausible = []
    for result in results:
        record = result['record']
        bestSimilarity = max(similarity(title, result.get('hit_title') or ''), similarity(title, record['title']))
        mentionsTapas = 'tapas.io' in (record.get('description') or '').lower()
        if bestSimilarity >= 0.6 or mentionsTapas:
            plausible.append(record['series_id'])

    candidates = []
    for seriesId in plausible[:maxDetails]:
        details = getSeries(seriesId)
        score, reasons = scoreSeries(details, title, author, tapasUrlName)
        candidates.append({**toMetadata(details), 'score': score, 'reasons': reasons})

    candidates.sort(key=lambda candidate: candidate['score'], reverse=True)

    if candidates == []:
        return {'match': None, 'confidence': 'none', 'score': 0, 'reasons': [], 'candidates': []}

    best = candidates[0]
    return {'match': best, 'confidence': confidenceFor(best['score']), 'score': best['score'],
            'reasons': best['reasons'], 'candidates': candidates[1:]}

# --------------- ---------------- ---------------
# --------------- MATCHING ACTIONS ---------------

def describeMatch(match):
    # A one line description of a match
    authors = ', '.join(match['writers'] + [artist for artist in match['artists'] if artist not in match['writers']])
    return f'{match["title"]} ({match["type"]}, {match["year"]}, by {authors or "unknown"}) [{match["shortId"]}] {match["url"]}'

def describeResult(result):
    if result['match'] is None:
        return 'no match found'

    return '{} confidence ({}) -> {} ({})'.format(result['confidence'], result['score'], describeMatch(result['match']),
                                                  ', '.join(result['reasons']) or 'nothing matched')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Searches mangaupdates.com for the metadata of a series and says how confident the match is.')
    parser.add_argument('title', type=str, help='Title of the series (as shown on tapas).')
    parser.add_argument('--author', type=str, default=None, help='Creator name(s) on tapas, comma separated.')
    parser.add_argument('--tapas-url', type=str, default=None, dest='tapasUrl', metavar='URL/name', help='Tapas url or url name of the series.')
    parser.add_argument('--novel', action='store_true', help='Look for a novel instead of a comic.')
    parser.add_argument('--json', action='store_true', help='Print the full result as json.')
    args = parser.parse_args()

    tapasUrlName = args.tapasUrl.strip().split('?')[0].rstrip('/').split('/')[-1] if args.tapasUrl else None
    result = findMetadata(args.title, args.author, tapasUrlName, args.novel)

    if args.json:
        json.dump(result, sys.stdout, indent=4)
        print()
    else:
        print(describeResult(result))
        for candidate in result['candidates'][:2]:
            print(f'  also: {describeMatch(candidate)} - score {candidate["score"]} ({", ".join(candidate["reasons"]) or "nothing matched"})')
