#!/bin/env python3

import argparse, json, os, re, shutil, sys, textwrap
from datetime import datetime

'''
Database handler for the tapas-dl helper
Does all the reading and writing of database.json (the series tdl-helper.py keeps track of)

Can be run on its own to browse the database: list the tracked series, look at the details
and metadata of one, or stop tracking it
Loaded by tdl-helper.py for all its database work
'''

scriptDir = os.path.dirname(os.path.abspath(__file__))

# Metadata with these confidences ends up in the cbz files
appliedConfidences = ('high', 'medium', 'confirmed', 'manual')

# --------------- DATABASE ACTIONS ---------------
# All commands that mess with the database dictionary
# and the database json file
# --------------- ---------------- ---------------
def loadDatabase(databaseJsonPath = 'database.json'):
    # Load the database from the json file
    database = {}

    if os.path.isfile(databaseJsonPath):
        with open(databaseJsonPath) as file:
            database = json.load(file)

        # Entries added from links without the https:// got the whole link as their url name, fix those
        for entry in allEntries(database):
            urlName = getUrlName(entry['urlName'])
            if urlName != entry['urlName']:
                # (The name made from the whole link, before tapas gave the real one)
                if entry['name'] == entry['urlName'].replace('-', ' ').title():
                    entry['name'] = getNameFromURL(urlName)
                entry['urlName'] = urlName
                entry['url'] = 'https://tapas.io/series/' + urlName
    else:
        database = initDatabase(databaseJsonPath)

    return database

def savedatabase(database, databaseJsonPath = 'database.json'):
    # Save the database data
    with open(databaseJsonPath, 'w') as file:
        json.dump(database, file, indent=4)

def initDatabase(databaseJsonPath = 'database.json'):
    # Initialize the database file if it doesn't exist
    initDatabase = {}
    initDatabase["comics"] = []
    initDatabase["comicsLastID"] = -1
    initDatabase["novels"] = []
    initDatabase["novelsLastID"] = -1
    initDatabase["updateCheckedDate"] = None

    savedatabase(initDatabase, databaseJsonPath)

    return initDatabase

def convertTime(database):
    # Convert the time strings in the database to python usable objects
    for item in allEntries(database):
        if item["lastCheckedDate"] is not None:
            item["lastCheckedDate"] = datetime.fromisoformat(item["lastCheckedDate"])

    if database['updateCheckedDate'] is not None:
        database['updateCheckedDate'] = datetime.fromisoformat(database["updateCheckedDate"])

    return database

def allEntries(database):
    # Every tracked series, comics first
    return database['comics'] + database['novels']

def createDataEntry(url, lastID, lastCheckedDate = None):
    # Create an entry with the relevant data
    # Everything starts off as a comic, it is moved to the novels once tapas-dl detects it as one
    dataEntry = {}

    if url != '':
        dataEntry['id'] = lastID + 1
        dataEntry["name"] = getNameFromURL(url)
        dataEntry["urlName"] = getUrlName(url)
        dataEntry["url"] = 'https://tapas.io/series/' + getUrlName(url)
        dataEntry["type"] = "unknown"
        dataEntry["author"] = None
        dataEntry["lastEpisodeId"] = None
        dataEntry["chapterCount"] = 0
        dataEntry["lastCheckedDate"] = lastCheckedDate

    return dataEntry

def addEntry(database, url):
    # Add an entry for the url to the database, unless it is already in there
    entry = findEntry(database, url)
    if entry is not None:
        print(f'Already tracking {entry["name"]}')
        return entry

    entry = createDataEntry(url, database['comicsLastID'])
    database['comics'].append(entry)
    database['comicsLastID'] = entry['id']
    print(f'Now tracking {entry["name"]}')

    return entry

def findEntry(database, search):
    # Find an entry by its url, url name or name
    for entry in allEntries(database):
        if getUrlName(search).lower() == entry['urlName'].lower() or search.lower() == entry['name'].lower():
            return entry

    return None

def updateEntry(entry, **fields):
    # Change fields of an entry (the database still has to be saved after)
    entry.update(fields)

    return entry

def removeEntry(database, search):
    entry = findEntry(database, search)
    if entry is not None:
        for key in ('comics', 'novels'):
            if entry in database[key]:
                database[key].remove(entry)

    return entry

def markAsNovel(database, entry):
    # Move an entry over to the novels list
    if entry in database['comics']:
        database['comics'].remove(entry)
        entry['id'] = database['novelsLastID'] + 1
        database['novelsLastID'] = entry['id']
        database['novels'].append(entry)
    entry['type'] = 'novel'

    # The metadata was looked up as a comic, so look it up again as a novel (unless it was picked by hand)
    if entry.get('metadata') is not None and entry['metadata']['confidence'] in ('high', 'medium', 'low', 'none', 'pending'):
        del entry['metadata']

def getUrlName(url):
    # Extract the url name of the item from the url
    url = url.strip().split('?')[0].rstrip('/')
    # (Links copied without the https:// still count as links)
    if re.match(r'^(https?://)?(www\.)?tapas\.io/series/.+$', url, re.IGNORECASE):
        return url[url.rindex('/') + 1:]

    return url

def getNameFromURL(url):
    # Extract the name of the item from the url
    return getUrlName(url).replace('-', ' ').title()

# --------------- ---------------- ---------------
# --------------- DATABASE ACTIONS ---------------

# --------------- METADATA ACTIONS ---------------
# Storing the mangaupdates metadata of an entry
# (looking it up is done by tdl-metadata.py)
# --------------- ---------------- ---------------
def appliedMetadata(entry):
    # The metadata that should end up in the cbz files, if any
    metadata = entry.get('metadata')
    if metadata is not None and metadata['applied']:
        return metadata['data']

    return None

def setMetadata(entry, match, confidence, score = None, reasons = []):
    entry['metadata'] = {
        'shortId': match['shortId'] if match else None,
        'seriesId': match['seriesId'] if match else None,
        'url': match['url'] if match else None,
        'confidence': confidence,
        'score': score,
        'reasons': reasons,
        'applied': confidence in appliedConfidences,
        'checkedDate': datetime.now().isoformat(),
        'data': {key: value for key, value in match.items() if key not in ('score', 'reasons')} if match else None
    }

def metadataText(entry):
    # A short label for the metadata state, e.g. 'high [gzipquz]'
    metadata = entry.get('metadata')
    if metadata is None:
        return 'not looked up'

    return metadata['confidence'] + (f' [{metadata["shortId"]}]' if metadata['shortId'] else '')

# --------------- ---------------- ---------------
# --------------- METADATA ACTIONS ---------------

# --------------- DISPLAY ACTIONS ---------------
# All functions that print the database
# in a readable way
# --------------- --------------- ---------------
def formatDate(date):
    if date is None:
        return 'never'

    return datetime.fromisoformat(date).strftime('%Y-%m-%d %H:%M')

def wrap(text, indent = '    '):
    width = max(40, shutil.get_terminal_size().columns - 1)
    return '\n'.join(textwrap.fill(paragraph, width, initial_indent=indent, subsequent_indent=indent)
                     for paragraph in text.splitlines() if paragraph.strip())

def printSeriesTable(entries):
    # One numbered row per series, the names are cut to fit the terminal
    if entries == []:
        print('No series tracked yet')
        return

    rows = [(str(number), entry['type'], entry['name'], str(entry['chapterCount']), formatDate(entry['lastCheckedDate']), metadataText(entry))
            for number, entry in enumerate(entries, 1)]
    headers = ('#', 'Type', 'Name', 'Chapters', 'Last checked', 'Metadata')
    widths = [max(len(row[column]) for row in rows + [headers]) for column in range(len(headers))]

    # Give the name column whatever is left of the terminal width
    otherWidth = sum(widths) - widths[2] + 2 * (len(headers) - 1)
    widths[2] = max(10, min(widths[2], shutil.get_terminal_size().columns - 1 - otherWidth))

    def formatRow(row):
        name = row[2] if len(row[2]) <= widths[2] else row[2][:widths[2] - 3] + '...'
        cells = [row[0].rjust(widths[0]), row[1].ljust(widths[1]), name.ljust(widths[2]),
                 row[3].rjust(widths[3]), row[4].ljust(widths[4]), row[5]]
        return '  '.join(cells).rstrip()

    print(formatRow(headers))
    for row in rows:
        print(formatRow(row))

def printSeriesDetails(entry):
    print(f'\n{entry["name"]}')
    print(f'  Type:            {entry["type"]}')
    print(f'  Url:             {entry["url"]}')
    print(f'  Creators:        {entry.get("author") or "unknown"}')
    print(f'  Chapters:        {entry["chapterCount"]}')
    print(f'  Last episode id: {entry["lastEpisodeId"]}')
    print(f'  Last checked:    {formatDate(entry["lastCheckedDate"])}')
    if entry.get('genres'):
        print(f'  Genres:          {", ".join(entry["genres"])}')
    print(f'  Metadata:        {metadataText(entry)}')
    if entry.get('summary'):
        print('  Summary (tapas):')
        print(wrap(entry['summary']))

def printMetadata(entry):
    metadata = entry.get('metadata')
    if metadata is None:
        print('\nNo metadata yet, it is looked up on the next download (or with: tdl-helper.py metadata)')
        return

    # Why the metadata isn't in the cbz files
    notApplied = {
        'skipped': 'You chose not to fetch metadata for this series, the cbz files use the info from tapas',
        'pending': 'The match wasn\'t sure enough and still needs your answer, run: tdl-helper.py metadata',
        'low': 'The match wasn\'t sure enough, so it isn\'t used',
        'none': 'Nothing was found on MangaUpdates'
    }

    print(f'\nMetadata for {entry["name"]}')
    print(f'  Confidence:      {metadata["confidence"]}' + (f' (score {metadata["score"]})' if metadata['score'] is not None else ''))
    if metadata['reasons']:
        print(f'  Because:         {", ".join(metadata["reasons"])}')
    print(f'  Looked up:       {formatDate(metadata["checkedDate"])}')
    if not metadata['applied']:
        reason = notApplied.get(metadata['confidence'], 'It isn\'t applied')
        print(f'  Not used:        {reason}')

    data = metadata['data']
    if data is None:
        return

    print(f'  {"Best guess" if not metadata["applied"] else "MangaUpdates"}:    {data["title"]} [{data["shortId"]}]')
    print(f'  Url:             {data["url"]}')
    print(f'  Type:            {data["type"]}, {data["year"] or "unknown year"}' + (f', {data["status"]}' if data['status'] else ''))
    for label, key in (('Other titles', 'altTitles'), ('Writers', 'writers'), ('Artists', 'artists'), ('Genres', 'genres'), ('Tags', 'tags')):
        if data.get(key):
            # Long lists continue under the start of the list
            width = max(40, shutil.get_terminal_size().columns - 1)
            print(textwrap.fill(', '.join(data[key]), width, initial_indent=f'  {label + ":":<17}', subsequent_indent=' ' * 19))
    if data.get('summary'):
        print('  Summary:')
        print(wrap(data['summary']))

# --------------- --------------- ---------------
# --------------- DISPLAY ACTIONS ---------------

# --------------- INTERACTIVE ACTIONS ---------------
# The interactive session when this script is
# run on its own
# --------------- ------------------ ---------------
def isInteractive():
    # TDL_FORCE_PROMPT lets the session be tested with piped input (same as in tdl-helper.py)
    return sys.stdin.isatty() or os.environ.get('TDL_FORCE_PROMPT') == '1'

def browseSeries(database, databaseJsonPath, entry):
    # The details of one series, returns False when the user wants to quit
    printSeriesDetails(entry)
    while True:
        answer = input('\n[m]etadata, [r]emove from database, [b]ack, [q]uit: ').strip().lower()
        if answer in ('m', 'metadata'):
            printMetadata(entry)
        elif answer in ('r', 'remove'):
            if input(f'Remove "{entry["name"]}"? Downloaded files are kept. [y/N]: ').strip().lower() in ('y', 'yes'):
                removeEntry(database, entry['urlName'])
                savedatabase(database, databaseJsonPath)
                print(f'Removed {entry["name"]}')
                return True
        elif answer in ('b', 'back', ''):
            return True
        elif answer in ('q', 'quit'):
            return False

def browseDatabase(database, databaseJsonPath):
    search = ''
    while True:
        entries = [entry for entry in allEntries(database)
                   if search.lower() in entry['name'].lower() or search.lower() in entry['urlName'].lower()]
        print(f'\nTracked series ({len(entries)}' + (f' matching "{search}"' if search else '') + ')')
        printSeriesTable(entries)

        answer = input('\nNumber to open a series, [f]ind by name' + (', [a]ll series' if search else '') + ', [q]uit: ').strip().lower()
        if answer.isdigit() and 1 <= int(answer) <= len(entries):
            if not browseSeries(database, databaseJsonPath, entries[int(answer) - 1]):
                return
        elif answer in ('f', 'find'):
            search = input('Part of the name: ').strip()
        elif answer in ('a', 'all'):
            search = ''
        elif answer in ('q', 'quit'):
            return
        else:
            print('Unknown choice')

# --------------- ------------------ ---------------
# --------------- INTERACTIVE ACTIONS ---------------


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Browse the series tracked by tdl-helper.py (database.json).')
    parser.add_argument('--data-dir', type=str, default=scriptDir, dest='dataDir', metavar='PATH',
                        help='Folder holding database.json (default: the script folder).')
    args = parser.parse_args()

    databaseJsonPath = os.path.join(os.path.abspath(args.dataDir), 'database.json')
    if not os.path.isfile(databaseJsonPath):
        # Don't create one here, it would end up in the wrong folder if the path is wrong
        print(f'No database found at {databaseJsonPath}')
        sys.exit(1)

    database = loadDatabase(databaseJsonPath)

    if not isInteractive():
        printSeriesTable(allEntries(database))
        sys.exit(0)

    try:
        browseDatabase(database, databaseJsonPath)
    except (EOFError, KeyboardInterrupt):
        print()
