import time
import threading
import psycopg2
import random

def run_load(thread_id):
    # Each thread gets its own connection
    try:
        conn = psycopg2.connect("")  # reads PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE
        cur = conn.cursor()
        print(f"✅ Thread-{thread_id} connected. Starting load...")
        
        while True:
            try:
                # 1. Fast query (High QPS noise)
                for _ in range(5):
                    cur.execute("SELECT 1")
                
                # Lock one of 5 shared rows until commit, so threads sometimes wait on each other
                cur.execute("UPDATE sim_counter SET n = n + 1 WHERE id = %s", [random.randint(1, 5)])

                # 2. Slow query (simulates heavy processing)
                # Sleep between 0.1s and 0.5s
                sleep_time = random.uniform(0.1, 0.5)
                cur.execute(f"SELECT pg_sleep({sleep_time})")
                
                # 3. Random "heavy" calculation
                cur.execute("SELECT count(*) FROM pg_stat_statements")
                
                conn.commit()
                # Tiny sleep to prevent crashing your laptop completely
                time.sleep(0.1)
                
            except Exception as e:
                print(f"⚠️ Thread-{thread_id} error: {e}")
                conn.rollback()
                time.sleep(1)
                
    except Exception as e:
        print(f"❌ Thread-{thread_id} connection failed: {e}")

if __name__ == "__main__":
    print("🚀 Starting Load Simulator with 5 concurrent threads...")
    with psycopg2.connect("") as conn, conn.cursor() as cur:
        cur.execute("CREATE TABLE IF NOT EXISTS sim_counter (id int PRIMARY KEY, n int NOT NULL)")
        cur.execute("INSERT INTO sim_counter SELECT g, 0 FROM generate_series(1, 5) g ON CONFLICT DO NOTHING")

    # Launch 5 parallel threads
    threads = []
    for i in range(5):
        t = threading.Thread(target=run_load, args=(i,))
        t.start()
        threads.append(t)
        
    # Keep main thread alive
    for t in threads:
        t.join()