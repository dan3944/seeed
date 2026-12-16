import aiohttp
import argparse
import asyncio
import csv
import datetime as dt
import logging
import os
import requests
from dataclasses import dataclass
from google.transit import gtfs_realtime_pb2
from PIL import Image, ImageDraw, ImageFont
from typing import Iterable, List
from zoneinfo import ZoneInfo


timezone = ZoneInfo("America/New_York")


async def main(stop_ids: List[str], directory: str):
    with open('gtfs_subway/stops.txt') as f:
        stop_id_to_name = {line['stop_id']: line['stop_name'] for line in csv.DictReader(f)}

    while True:
        try:
            logging.info('Fetching feeds...')
            feeds = await _fetch_feeds([
                'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs',
                'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-ace',
                'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-bdfm',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-g',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-jz',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-nqrw',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-si',
            ])
            arrivals = [
                Arrival(stop, entity.trip_update.trip.route_id)
                for feed in feeds
                for entity in feed.entity
                for stop in entity.trip_update.stop_time_update
                if stop.arrival.time
            ]
            for i, stop_id in enumerate(stop_ids):
                image = _draw_arrivals(i,
                                       [stop_id_to_name.get(stop_id, stop_id) for stop_id in stop_ids],
                                       (a for a in arrivals if a.stop_id == stop_id))
                file = os.path.join(directory, f'arrivals{i}.png')
                logging.info(f'Saving {file}..')
                image.save(file, optimize=True)

        except Exception as e:
            logging.error(f'Caught exception: {e}')

        logging.info('sleeping...')
        await asyncio.sleep(10)


@dataclass(init=False)
class Arrival:
    route_id: str
    stop_id: str
    direction: str
    when: dt.datetime

    def __init__(self, event: gtfs_realtime_pb2.TripUpdate.StopTimeUpdate, route_id: str):
        if not event.stop_id:
            raise Exception(f'Arrival() missing stop_id from event: {event}')
        self.route_id = route_id
        self.stop_id = event.stop_id[:-1]
        self.direction = event.stop_id[-1]
        self.when = dt.datetime.fromtimestamp(event.arrival.time, tz=timezone)


    def wait_minutes(self, now: dt.datetime) -> int:
        wait_time = self.when - now
        return wait_time.seconds // 60 + wait_time.days * 24 * 60


async def _fetch_feeds(urls: List[str]) -> List[gtfs_realtime_pb2.FeedMessage]:
    async def fetch_feed(url: str, session) -> gtfs_realtime_pb2.FeedMessage:
        async with session.get(url=url) as response:
            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(await response.read())
            return feed

    async with aiohttp.ClientSession() as session:
        return await asyncio.gather(*(fetch_feed(url, session) for url in urls))


def _draw_arrivals(n: int, stop_names: List[str], arrivals: Iterable[Arrival]) -> Image:
    now = dt.datetime.now(timezone)
    arrivals = [a for a in arrivals if a.when >= now]
    arrivals.sort(key=lambda arrival: arrival.when)
    uptown = [a for a in arrivals if a.direction == 'N']
    downtown = [a for a in arrivals if a.direction == 'S']

    IMG_WIDTH = 1872
    IMG_HEIGHT = 1404
    CIRCLE_RADIUS = 72
    CIRCLE_PADDING = 24
    CELL_HEIGHT = (CIRCLE_RADIUS + CIRCLE_PADDING) * 2
    # FOOTER_HEIGHT = CELL_HEIGHT
    # HEADER_HEIGHT = (IMG_HEIGHT - FOOTER_HEIGHT) % CELL_HEIGHT
    HEADER_HEIGHT = IMG_HEIGHT % CELL_HEIGHT
    BLACK, WHITE = 0, 1

    img = Image.new("1", (IMG_WIDTH, IMG_HEIGHT), color=WHITE)
    draw = ImageDraw.Draw(img)
    draw.fontmode = "1"  # To make the file size smaller

    def write(text: str, *, x: float, y: float, color=BLACK, size=CELL_HEIGHT * 0.6, **kwargs):
        draw.text((x, y), text, color, ImageFont.load_default(size=size), **kwargs)

    write(f'Updated at {now:%-I:%M %p}',
          x=IMG_WIDTH / 2,
          y=HEADER_HEIGHT / 2,
          size=HEADER_HEIGHT * 0.8,
          anchor='mm')

    def draw_arrival(arrival: Arrival, *, x: float, i: int):
        draw.line([(x,                 (i + 1) * CELL_HEIGHT + HEADER_HEIGHT),
                   (x + IMG_WIDTH / 2, (i + 1) * CELL_HEIGHT + HEADER_HEIGHT)],
                  fill=BLACK)
        draw.circle((x + CIRCLE_RADIUS + CIRCLE_PADDING, (i + 1.5) * CELL_HEIGHT + HEADER_HEIGHT),
                    CIRCLE_RADIUS,
                    fill=BLACK)
        write(arrival.route_id,
              x=x + CIRCLE_RADIUS + CIRCLE_PADDING,
              y=(i + 1.5) * CELL_HEIGHT + HEADER_HEIGHT,
              color=WHITE,
              anchor='mm')
        minutes = arrival.wait_minutes(now)
        write('1 minute' if minutes == 1 else f'{minutes} minutes',
              x=x + (CIRCLE_RADIUS + CIRCLE_PADDING) * 2,
              y=(i + 1.5) * CELL_HEIGHT + HEADER_HEIGHT,
              anchor='lm')

    write('Uptown',   x=CIRCLE_PADDING,                 y=CELL_HEIGHT * 0.5 + HEADER_HEIGHT, anchor='lm')
    write('Downtown', x=IMG_WIDTH / 2 + CIRCLE_PADDING, y=CELL_HEIGHT * 0.5 + HEADER_HEIGHT, anchor='lm')

    for i, arrival in enumerate(uptown):
        draw_arrival(arrival, x=0, i=i)

    for i, arrival in enumerate(downtown):
        draw_arrival(arrival, x=IMG_WIDTH / 2, i=i)

    for i, stop_name in enumerate(stop_names[:3]):
        is_stop_selected = i == n
        RECT_WIDTH = IMG_WIDTH / 3
        draw.rectangle([RECT_WIDTH * i, IMG_HEIGHT - CELL_HEIGHT, RECT_WIDTH * (i + 1), IMG_HEIGHT],
                       fill=BLACK if is_stop_selected else WHITE,
                       outline=BLACK)
        write(stop_name,
              x=RECT_WIDTH * (i + 0.5),
              y=IMG_HEIGHT - CELL_HEIGHT / 2,
              # size=FOOTER_HEIGHT / 2,
              color=WHITE if is_stop_selected else BLACK,
              anchor='mm')

    return img


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument('-s', '--stop_ids', required=True, nargs='+', help='The stop IDs to display (from stops.txt)')
    parser.add_argument('-d', '--directory', required=True, help='The directory to write the images to')
    args = parser.parse_args()
    asyncio.run(main(args.stop_ids, args.directory))
