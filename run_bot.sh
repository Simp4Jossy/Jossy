#!/bin/bash
cd "$(dirname "$0")"

echo "🚀 Starting Jossy Bot continuous service..."
while true; do
    python bot.py
    echo "⚠️ Bot process stopped or crashed. Restarting in 3 seconds..."
    sleep 3
done

