package main

import (
	"context"
	"log/slog"
	"sync"
	"time"

	"github.com/nats-io/nats.go"
	"go.laravel.com/config"
	"go.laravel.com/db"
	"go.laravel.com/queue"
)

const natsQueueFallback = time.Second

// natsQueue keeps all jobs and leases in Laravel's database queue.
// NATS messages only tell an idle worker to check its queues again.
type natsQueue struct {
	database config.QueueConnection
	url      string
	subject  string
	wake     chan struct{}

	connect   sync.Once
	subscribe sync.Once
	client    *nats.Conn
}

func (q *natsQueue) databaseDriver(ctx context.Context) *queue.DatabaseDriver {
	if q.database.Connection != "" {
		ctx = db.Connection(ctx, q.database.Connection)
	}
	return queue.NewDatabaseDriver(db.From(ctx), q.database.Table)
}

func (q *natsQueue) connection() *nats.Conn {
	q.connect.Do(func() {
		client, err := nats.Connect(
			q.url, nats.Name("Gate queue wakeup"), nats.Timeout(250*time.Millisecond),
			nats.RetryOnFailedConnect(true), nats.MaxReconnects(-1), nats.ReconnectBufSize(-1),
		)
		if err != nil {
			slog.Warn("Gate could not initialize NATS queue notifications; using SQLite polling")
			return
		}
		q.client = client
	})
	return q.client
}

func (q *natsQueue) notify() {
	if client := q.connection(); client != nil {
		// A failed or lost signal leaves the durable job available for the next poll.
		_ = client.Publish(q.subject, nil)
	}
}

func (q *natsQueue) Push(ctx context.Context, name string, payload []byte, delay time.Duration) error {
	if err := q.databaseDriver(ctx).Push(ctx, name, payload, delay); err != nil {
		return err
	}
	if delay <= 0 {
		q.notify()
	}
	return nil
}

func (q *natsQueue) PushBulk(ctx context.Context, name string, payloads [][]byte) error {
	err := q.databaseDriver(ctx).PushBulk(ctx, name, payloads)
	if len(payloads) > 0 {
		q.notify()
	}
	return err
}

func (q *natsQueue) Reserve(ctx context.Context, names []string) (queue.Reserved, error) {
	q.subscribe.Do(func() {
		if client := q.connection(); client != nil {
			subscription, err := client.Subscribe(q.subject, func(_ *nats.Msg) {
				select {
				case q.wake <- struct{}{}:
				default:
				}
			})
			if err != nil {
				slog.Warn("Gate could not subscribe to NATS queue notifications; using SQLite polling")
				return
			}
			_ = subscription.SetPendingLimits(64, 4096)
		}
	})
	driver := q.databaseDriver(ctx)
	job, err := driver.Reserve(ctx, names)
	if job != nil || err != nil {
		return job, err
	}

	timer := time.NewTimer(natsQueueFallback)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-q.wake:
	case <-timer.C:
	}
	return driver.Reserve(ctx, names)
}

func (q *natsQueue) Clear(ctx context.Context, name string) (int64, error) {
	return q.databaseDriver(ctx).Clear(ctx, name)
}

func (q *natsQueue) Sizes(ctx context.Context, name string) (queue.Sizes, error) {
	return q.databaseDriver(ctx).Sizes(ctx, name)
}

func (q *natsQueue) Close() error {
	q.connect.Do(func() {})
	if q.client != nil {
		q.client.Close()
	}
	return nil
}
