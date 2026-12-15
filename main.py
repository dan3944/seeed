import aiohttp
import argparse
import asyncio
import csv
import datetime as dt
import logging
import requests
from dataclasses import dataclass
from google.transit import gtfs_realtime_pb2
from PIL import Image, ImageDraw, ImageFont
from typing import Iterable, List
from zoneinfo import ZoneInfo


timezone = ZoneInfo("America/New_York")


async def main(stop_id: str, file: str):
    with open('gtfs_subway/stops.txt') as f:
        stop_name = next(line['stop_name'] for line in csv.DictReader(f) if line['stop_id'] == stop_id)

    while True:
        try:
            logging.info('Fetching feeds...')
            feeds = await _fetch_feeds([
                'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-ace',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-bdfm',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-g',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-jz',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-l',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-nqrw',
                # 'https://api-endpoint.mta.info/Dataservice/mtagtfsfeeds/nyct%2Fgtfs-si',  # Staten Island Railroad:
            ])
            arrivals = (
                Arrival(stop, entity.trip_update.trip.route_id)
                for feed in feeds
                for entity in feed.entity
                for stop in entity.trip_update.stop_time_update
                if stop.arrival.time
            )
            image = _draw_arrivals(stop_name, (a for a in arrivals if a.stop_id == stop_id))
            logging.info('Saving image...')
            image.save(file)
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


def _draw_arrivals(stop_name: str, arrivals: Iterable[Arrival]) -> Image:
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

    def blackness(prop: float) -> int:
        return int((1 - prop) * 255)

    # "L" means 8-bit pixels (grayscale, 0 to 255)
    img = Image.new("L", (IMG_WIDTH, IMG_HEIGHT), color=blackness(0))
    draw = ImageDraw.Draw(img)

    def write(text: str, *, x: float, y: float, color=blackness(1), size=CELL_HEIGHT * 0.6, **kwargs):
        draw.text((x, y), text, color, ImageFont.load_default(size=size), **kwargs)

    def draw_arrival(arrival: Arrival, *, x: float, i: int):
        draw.line([(x, (i + 2) * CELL_HEIGHT),
                   (x + IMG_WIDTH / 2, (i + 2) * CELL_HEIGHT)],
                  blackness(1))
        draw.circle((x + CIRCLE_RADIUS + CIRCLE_PADDING, (i + 2.5) * CELL_HEIGHT),
                    CIRCLE_RADIUS,
                    fill=blackness(0.8))
        write(arrival.route_id,
              x=x + CIRCLE_RADIUS + CIRCLE_PADDING,
              y=(i + 2.5) * CELL_HEIGHT,
              color=blackness(0),
              anchor='mm')
        minutes = arrival.wait_minutes(now)
        write('1 minute' if minutes == 1 else f'{minutes} minutes',
              x=x + (CIRCLE_RADIUS + CIRCLE_PADDING) * 2,
              y=(i + 2.5) * CELL_HEIGHT,
              anchor='lm')

    write(stop_name, x=IMG_WIDTH / 2, y=CELL_HEIGHT / 2, anchor='mm')
    write('Uptown', x=CIRCLE_PADDING, y=CELL_HEIGHT * 1.5, anchor='lm')
    write('Downtown', x=IMG_WIDTH / 2 + CIRCLE_PADDING, y=CELL_HEIGHT * 1.5, anchor='lm')

    for i, arrival in enumerate(uptown):
        draw_arrival(arrival, x=0, i=i)

    for i, arrival in enumerate(downtown):
        draw_arrival(arrival, x=IMG_WIDTH / 2, i=i)

    write(f'Updated at {now:%-I:%M %p}', x=IMG_WIDTH / 2, y=CELL_HEIGHT, size=54, anchor='mm')
    return img


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument('-s', '--stop_id', required=True, help='The stop ID to display (from stops.txt)')
    parser.add_argument('-f', '--file', required=True, help='The file to write the images to')
    args = parser.parse_args()
    asyncio.run(main(args.stop_id, args.file))
