package cloudcompute

import (
	"errors"
	"fmt"
	"reflect"
	"sync"
	"testing"

	"github.com/google/uuid"
	ccsdk "github.com/usace-cloud-compute/cc-go-sdk"
)

type closeoutProvider struct {
	ComputeProvider
	mu   sync.Mutex
	jobs []*Job
	err  error
}

type closeoutProcessor struct{ err error }

func (p closeoutProcessor) Process(event Event) (Event, error) {
	if p.err != nil {
		return event, p.err
	}
	values := event.Manifests[0].Inputs.PayloadAttributes["nested"].(map[string]any)["values"].([]int64)
	values[0] = 99
	event.Manifests[0].Command[0] = "changed"
	event.Manifests[0].Inputs.Environment[0].Value = "changed"
	event.AdditionalEventEnvVars[0].Value = "changed"
	// This test isolates copying from the store transport.
	event.Manifests[0].Inputs.PayloadAttributes = nil
	return event, nil
}

type closeoutBadGenerator struct{ err error }

func (g closeoutBadGenerator) NextEvent() (Event, bool, error) { return Event{}, false, g.err }

func TestCloseoutNestedValuesAndErrors(t *testing.T) {
	t.Run("nested types and backing arrays", func(t *testing.T) {
		cc, prototype, provider := closeoutCompute(t, 1)
		prototype.Manifests[0].Inputs.PayloadAttributes = ccsdk.PayloadAttributes{"nested": map[string]any{"values": []int64{7, 9007199254740993}}}
		prototype.Manifests[0].Command = []string{"original"}
		prototype.Manifests[0].Inputs.Environment = KeyValuePairs{{Name: "KEY", Value: "original"}}
		prototype.AdditionalEventEnvVars = KeyValuePairs{{Name: "EXTRA", Value: "original"}}
		prototype.Manifests[0].payloadID = uuid.New()
		cc.Events = NewEventList([]Event{prototype})
		cc.EventProcessor = closeoutProcessor{}
		if err := cc.RunParallel(1); err != nil {
			t.Fatal(err)
		}
		values := prototype.Manifests[0].Inputs.PayloadAttributes["nested"].(map[string]any)["values"].([]int64)
		if values[0] != 7 || values[1] != 9007199254740993 || prototype.Manifests[0].Command[0] != "original" || prototype.Manifests[0].Inputs.Environment[0].Value != "original" || prototype.AdditionalEventEnvVars[0].Value != "original" {
			t.Fatal("nested data was aliased or numeric type changed")
		}
		if provider.jobs[0].PayloadID != prototype.Manifests[0].payloadID {
			t.Fatal("preassigned payload identity changed")
		}
	})
	t.Run("processor", func(t *testing.T) {
		cc, _, _ := closeoutCompute(t, 1)
		sentinel := errors.New("processor failure")
		cc.EventProcessor = closeoutProcessor{sentinel}
		if err := cc.RunParallel(2); !errors.Is(err, sentinel) {
			t.Fatalf("lost processor error: %v", err)
		}
	})
	t.Run("last invalid generator event", func(t *testing.T) {
		cc, _, _ := closeoutCompute(t, 1)
		sentinel := errors.New("generator failure")
		cc.Events = closeoutBadGenerator{sentinel}
		if err := cc.RunParallel(1); !errors.Is(err, sentinel) {
			t.Fatalf("lost generator error: %v", err)
		}
	})
	t.Run("payload store", func(t *testing.T) {
		t.Setenv(ccsdk.CcStoreType, "invalid-closeout-store")
		cc, prototype, provider := closeoutCompute(t, 1)
		prototype.Manifests[0].Inputs.PayloadAttributes = ccsdk.PayloadAttributes{"value": 1}
		cc.Events = NewEventList([]Event{prototype})
		if err := cc.RunParallel(1); err == nil {
			t.Fatal("lost payload store failure")
		}
		if len(provider.jobs) != 0 {
			t.Fatal("submitted incomplete event after payload failure")
		}
	})
	t.Run("invalid concurrency", func(t *testing.T) {
		cc, _, _ := closeoutCompute(t, 1)
		for _, n := range []int{0, -1} {
			if err := cc.RunParallel(n); err == nil {
				t.Fatal("invalid concurrency accepted")
			}
		}
	})
}

func (p *closeoutProvider) SubmitJobs(in SubmitJobsInput) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	for _, job := range in.Jobs {
		// A provider may retain and mutate its owned submission structures.
		job.Parameters["provider"] = job.Tags["job"]
		p.jobs = append(p.jobs, job)
	}
	return p.err
}

type closeoutStore struct{ err error }

func (s closeoutStore) SaveJob(uuid.UUID, uuid.UUID, string, *Job) error { return s.err }

func closeoutCompute(t *testing.T, concurrency int) (*CloudCompute, Event, *closeoutProvider) {
	t.Helper()
	first, second := uuid.New(), uuid.New()
	prototype := Event{ID: uuid.New(), EventIdentifier: "prototype", Manifests: []ComputeManifest{
		{ManifestID: first, Tags: map[string]string{"original": "yes"}, Inputs: PluginInputs{Parameters: map[string]string{"original": "yes"}}},
		{ManifestID: second, Dependencies: []uuid.UUID{first}, Tags: map[string]string{"original": "yes"}, Inputs: PluginInputs{Parameters: map[string]string{"original": "yes"}}},
	}}
	generator, err := NewArrayEventGenerator(prototype, nil, 1, 24)
	if err != nil {
		t.Fatal(err)
	}
	provider := &closeoutProvider{}
	return &CloudCompute{ID: uuid.New(), Events: generator, ComputeProvider: provider}, prototype, provider
}

func TestCloseoutPrototypeImmutable(t *testing.T) {
	cc, prototype, provider := closeoutCompute(t, 1)
	if err := cc.RunParallel(1); err != nil {
		t.Fatal(err)
	}
	for _, m := range prototype.Manifests {
		if !reflect.DeepEqual(m.Tags, map[string]string{"original": "yes"}) || !reflect.DeepEqual(m.Inputs.Parameters, map[string]string{"original": "yes"}) {
			t.Fatal("RunParallel mutated generator prototype tags or parameters")
		}
	}
	if len(provider.jobs) != 48 {
		t.Fatalf("got %d jobs", len(provider.jobs))
	}
}

func TestCloseoutParallelIdentity(t *testing.T) {
	for _, concurrency := range []int{1, 2, 10} {
		t.Run(fmt.Sprint(concurrency), func(t *testing.T) {
			cc, _, provider := closeoutCompute(t, concurrency)
			if err := cc.RunParallel(concurrency); err != nil {
				t.Fatal(err)
			}
			if len(provider.jobs) != 48 {
				t.Fatalf("got %d jobs", len(provider.jobs))
			}
			ids := map[uuid.UUID]bool{}
			for _, job := range provider.jobs {
				if ids[job.ID] || job.Tags["job"] != job.ID.String() || job.Parameters["provider"] != job.ID.String() {
					t.Fatal("job identity or owned data crossed event boundaries")
				}
				ids[job.ID] = true
			}
		})
	}
}

func TestCloseoutWorkerErrors(t *testing.T) {
	sentinel := errors.New("closeout injected failure")
	for _, stage := range []string{"submit", "store"} {
		t.Run(stage, func(t *testing.T) {
			cc, _, provider := closeoutCompute(t, 1)
			if stage == "submit" {
				provider.err = sentinel
			} else {
				cc.JobStore = closeoutStore{sentinel}
			}
			if err := cc.RunParallel(1); !errors.Is(err, sentinel) {
				t.Fatalf("lost %s failure: %v", stage, err)
			}
		})
	}
}
