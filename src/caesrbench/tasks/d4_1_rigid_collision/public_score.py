"""Bounded trusted subprocess entry point for public demonstration feedback only."""
import argparse
from pathlib import Path
from .score import make_scorer
from .state import read_json, write_json


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--public', type=Path, required=True)
    parser.add_argument('--demo', required=True)
    parser.add_argument('--execution', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    demos = args.public/'demos'
    if args.demo not in [p.name for p in demos.iterdir() if p.is_dir()]:
        raise ValueError('Unknown public demonstration')
    episode = demos/args.demo
    config = read_json(args.public/'evaluation.json')
    score = make_scorer(read_json(args.public/'scene.json'), args.public, config).score(
        read_json(episode/'response_states.json'), read_json(args.execution)['states'],
        read_json(episode/'output_times_s.json'))
    write_json(args.output, score)


if __name__ == '__main__':
    main()
