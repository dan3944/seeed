import aiohttp
import argparse
import asyncio
import csv
import datetime as dt
import json
import logging
import os
import requests
from collections import defaultdict
from dataclasses import dataclass
from google.transit import gtfs_realtime_pb2
from PIL import Image, ImageDraw, ImageFont
from typing import Any, Iterable, List
from zoneinfo import ZoneInfo


timezone = ZoneInfo("America/New_York")


def render_direction(direction: str) -> str:
    if direction == 'N':
        return 'Uptown'
    elif direction == 'S':
        return 'Downtown'
    else:
        return direction


@dataclass(init=False)
class Arrival:
    route_id: str
    direction: str
    when: dt.datetime

    def __init__(self, event: gtfs_realtime_pb2.TripUpdate.StopTimeUpdate, route_id: str):
        self.route_id = route_id
        self.direction = event.stop_id[-1]
        self.when = dt.datetime.fromtimestamp(event.arrival.time, tz=timezone)

    def wait_minutes(self, now: dt.datetime) -> int:
        wait_time = self.when - now
        return wait_time.seconds // 60 + wait_time.days * 24 * 60


@dataclass(frozen=True)
class Stop:
    id: str
    name: str
    arrivals: List[Arrival]

    def json(self, now: dt.datetime) -> dict[str, Any]:
        arrivals_by_dir = defaultdict(list)
        for a in self.arrivals:
            if a.wait_minutes(now) >= 0:
                arrivals_by_dir[a.direction].append({'route': a.route_id, 'minutes': a.wait_minutes(now)})
        for arrivals in arrivals_by_dir.values():
            arrivals.sort(key=lambda a: a['minutes'])
            del arrivals[5:]

        return {
            'title': self.name,
            'subtitle': '/'.join(sorted(set(a.route_id for a in self.arrivals))),
            'directions': [
                {'direction': render_direction(direction), 'arrivals': arrivals}
                for direction, arrivals in sorted(arrivals_by_dir.items(), key=lambda item: render_direction(item[0]))
            ]
        }


class ArrivalData:
    def __init__(self, requested_stop_ids: List[str]):
        if len(requested_stop_ids) > 3:
            logging.warning('Cannot render more than three stops')

        with open('gtfs_subway/stops.txt') as f:
            self._stops_by_id = {
                row['stop_id']: Stop(id=row['stop_id'], name=row['stop_name'], arrivals=[])
                for row in csv.DictReader(f)
                if row['stop_id'] in requested_stop_ids
            }

        self._stops = []
        for id in requested_stop_ids:
            stop = self._stops_by_id.get(id)
            if stop:
                self._stops.append(stop)
            else:
                logging.warning(f'Unrecognized stop_id: {id}')

    def clear_arrivals(self):
        for stop in self._stops:
            stop.arrivals.clear()

    def add_arrivals(self, feed: gtfs_realtime_pb2.FeedMessage):
        for entity in feed.entity:
            for event in entity.trip_update.stop_time_update:
                if not event.arrival.time:
                    continue
                stop = self._stops_by_id.get(event.stop_id[:-1])
                if stop:
                    stop.arrivals.append(Arrival(event, entity.trip_update.trip.route_id))

    def draw_images(self) -> Iterable[Image.Image]:
        for stop in self._stops[:3]:
            yield self._draw(stop)

    def json(self) -> dict[str, Any]:
        now = dt.datetime.now(timezone)
        return {
            'updated': now.strftime('%-I:%M %p'),
            'stops': [stop.json(now) for stop in self._stops]
        }


    def _draw(self, stop: Stop) -> Image.Image:
        now = dt.datetime.now(timezone)
        arrivals = [a for a in stop.arrivals if a.when >= now]
        arrivals.sort(key=lambda arrival: arrival.when)
        uptown = [a for a in arrivals if a.direction == 'N']
        downtown = [a for a in arrivals if a.direction == 'S']

        IMG_WIDTH = 1872
        IMG_HEIGHT = 1404
        CIRCLE_RADIUS = 69
        CIRCLE_PADDING = CIRCLE_RADIUS / 3
        CELL_HEIGHT = (CIRCLE_RADIUS + CIRCLE_PADDING) * 2
        FOOTER_HEIGHT = IMG_HEIGHT * 0.15
        HEADER_HEIGHT = (IMG_HEIGHT - FOOTER_HEIGHT) % CELL_HEIGHT
        BLACK, WHITE = 0, 1

        img = Image.new("1", (IMG_WIDTH, IMG_HEIGHT), color=WHITE)
        draw = ImageDraw.Draw(img)
        draw.fontmode = "1"  # To make the file size smaller

        def write(text: str, *, x: float, y: float, color=BLACK, size=CELL_HEIGHT * 0.6, **kwargs):
            draw.text((x, y), text, color, ImageFont.load_default(size=size), **kwargs)

        write(f'Updated at {now:%-I:%M %p}',
              x=IMG_WIDTH / 2,
              y=HEADER_HEIGHT,
              size=HEADER_HEIGHT * 0.7,
              anchor='mb')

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

        for i, s in enumerate(self._stops[:3]):
            is_stop_selected = s == stop
            RECT_WIDTH = IMG_WIDTH / 3
            draw.rectangle([RECT_WIDTH * i, IMG_HEIGHT - FOOTER_HEIGHT, RECT_WIDTH * (i + 1), IMG_HEIGHT],
                           fill=BLACK if is_stop_selected else WHITE,
                           outline=BLACK)
            write(s.name,
                  x=RECT_WIDTH * (i + 0.5),
                  y=IMG_HEIGHT - FOOTER_HEIGHT * 0.7,
                  color=WHITE if is_stop_selected else BLACK,
                  anchor='mm')
            routes = sorted(set(arrival.route_id for arrival in s.arrivals))
            write('/'.join(routes),
                  x=RECT_WIDTH * (i + 0.5),
                  y=IMG_HEIGHT - FOOTER_HEIGHT * 0.25,
                  color=WHITE if is_stop_selected else BLACK,
                  size=CELL_HEIGHT * 0.4,
                  anchor='mm')

        return img



async def main(requested_stop_ids: List[str], directory: str):
    data = ArrivalData(requested_stop_ids)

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
            
            data.clear_arrivals()
            for feed in feeds:
                data.add_arrivals(feed)
            
            json_file = os.path.join(directory, 'arrivals.json')
            logging.info(f'Saving {json_file}...')
            with open(json_file, 'w') as f:
                f.write(json.dumps(data.json()))

            for i, image in enumerate(data.draw_images()):
                file = os.path.join(directory, f'arrivals{i}.png')
                logging.info(f'Saving {file}..')
                image.save(file, optimize=True)

        except Exception as e:
            logging.error(f'Caught exception: {e}')

        await asyncio.sleep(10)


async def _fetch_feeds(urls: List[str]) -> List[gtfs_realtime_pb2.FeedMessage]:
    async def fetch_feed(url: str, session) -> gtfs_realtime_pb2.FeedMessage:
        async with session.get(url=url) as response:
            feed = gtfs_realtime_pb2.FeedMessage()
            feed.ParseFromString(await response.read())
            return feed

    async with aiohttp.ClientSession() as session:
        return await asyncio.gather(*(fetch_feed(url, session) for url in urls))


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument('-s', '--stop_ids', required=True, nargs='+', help='The stop IDs to display (from stops.txt)')
    parser.add_argument('-d', '--directory', required=True, help='The directory to write the images to')
    args = parser.parse_args()
    asyncio.run(main(args.stop_ids, args.directory))
