I reproduced two related defects in `CloudCompute.RunParallel` on main commit `71d2ea4093692e232e5db53c3ba37fa1c325d9f0a` (also reproduced on `523cd82cbe02ea3edf0b03fc799aff26259493fe`).

1. Events from `NewArrayEventGenerator` share mutable manifest maps/slices with the prototype. Submission tagging and provider parameter mutation can change the prototype and other jobs; the Go race detector reports concurrent map access at submission concurrency 2 and 10. Prototype mutation also reproduces at concurrency 1.
2. Provider submission and job-store errors are logged inside workers, while `RunParallel` returns nil. A caller cannot reliably tell that submission or persistence failed.

Expected: each submitted event owns its mutable data, event/job/manifest identities and dependency relationships are retained, and worker failures reach the caller.

The proposed patch below copies the JSON-compatible acyclic submission graph before dispatch, preserves concrete numeric types and private scalar payload identity, and aggregates wrapped errors after workers finish. It also rejects nonpositive concurrency and returns generator, sorting, processor and payload-writing errors. Successful asynchronous submission remains distinct from eventual job completion. This does not change cancellation policy or claim validation of every provider.

Reproduction (Go 1.25.0, Linux amd64; synthetic inputs, no credentials or cloud account required): save the test below as `closeout_concurrency_test.go` in the repository root at the cited main commit, then run:

```sh
go test -race -run 'TestCloseout(PrototypeImmutable|ParallelIdentity|WorkerErrors)$' -count=1 -timeout=30s .
```

Unpatched: prototype/identity assertions and injected submission/store-error assertions fail; concurrent cases report data races. Patched: `go test -race -run TestCloseout -count=5 .` passes. The limited unpatched selection deliberately avoids the invalid-concurrency and terminal-generator cases, which the patch also fixes. The current-main tests use SDK `v0.0.0-20260713194439-5257907f1faa`; the older commit has different provider/store method signatures.

The patch and regression tests are offered for maintainer review; no upstream adoption is implied.

<details><summary>Regression tests</summary>

```go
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

func (p *closeoutProvider) SubmitJobs(in SubmitJobsInput) (string, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for _, job := range in.Jobs {
		// A provider may retain and mutate its owned submission structures.
		job.Parameters["provider"] = job.Tags["job"]
		p.jobs = append(p.jobs, job)
	}
	return "event-name", p.err
}

type closeoutStore struct{ err error }

func (s closeoutStore) SaveJob(uuid.UUID, uuid.UUID, string, string, *Job) error { return s.err }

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

```
</details>

<details><summary>Proposed patch against the cited main commit</summary>

```diff
diff --git a/cloudcompute.go b/cloudcompute.go
index fceb56b..14c2a7d 100644
--- a/cloudcompute.go
+++ b/cloudcompute.go
@@ -3,8 +3,9 @@ package cloudcompute
 import (
 	"errors"
 	"fmt"
-	"log"
+	"reflect"
 	"strings"
+	"sync"
 
 	. "github.com/usace-cloud-compute/cc-go-sdk"
 	"github.com/usace-cloud-compute/cloudcompute/utils"
@@ -62,6 +63,16 @@ func (cc *CloudCompute) Run() error {
 // currently an event number of -1 represents an invalid event received from the event generator.
 // These events are skipped
 func (cc *CloudCompute) RunParallel(concurrency int) error {
+	if concurrency < 1 {
+		return fmt.Errorf("submission concurrency must be positive: %d", concurrency)
+	}
+	var failureMu sync.Mutex
+	var failures []error
+	recordFailure := func(err error) {
+		failureMu.Lock()
+		defer failureMu.Unlock()
+		failures = append(failures, err)
+	}
 	//cc.submissionIdMap = make(map[uuid.UUID]string)
 
 	cr := NewConcurrentRunner(concurrency)
@@ -74,17 +85,26 @@ func (cc *CloudCompute) RunParallel(concurrency int) error {
 		//processing will continue when a valid event is generated.  An example would be
 		//generating events from csv that includes invalid values (emply starting or ending values)
 		if eventErr != nil {
-			log.Printf("error generating next event: %s\n", eventErr)
+			recordFailure(fmt.Errorf("generate event: %w", eventErr))
+			if !hasNext {
+				break
+			}
 			continue
 		}
 
+		// Generators can return shallow copies of one template. Copy before the
+		// generator advances or any worker sorts, processes, or tags the event.
+		event.Manifests = cloneSubmissionValue(reflect.ValueOf(event.Manifests)).Interface().([]ComputeManifest)
+		event.AdditionalEventEnvVars = cloneSubmissionValue(reflect.ValueOf(event.AdditionalEventEnvVars)).Interface().(KeyValuePairs)
+
 		cr.Run(func(event Event) {
 
 			//start by sorting the manifests if necessary
 			if !event.sorted {
 				err := event.SortManifests()
 				if err != nil {
-					log.Printf("unable to sort the manifests for event %s: %s", event.EventIdentifier, err)
+					recordFailure(fmt.Errorf("sort event %s: %w", event.EventIdentifier, err))
+					return
 				}
 			}
 
@@ -101,7 +121,7 @@ func (cc *CloudCompute) RunParallel(concurrency int) error {
 				eventIdentifier := event.EventIdentifier
 				event, err = cc.EventProcessor.Process(event)
 				if err != nil {
-					log.Printf("error postprocessing the event. identifier %s, error %s\n", eventIdentifier, err)
+					recordFailure(fmt.Errorf("process event %s: %w", eventIdentifier, err))
 					return
 				}
 			}
@@ -118,7 +138,7 @@ func (cc *CloudCompute) RunParallel(concurrency int) error {
 				if len(manifest.Inputs.PayloadAttributes) > 0 || len(manifest.Inputs.DataSources) > 0 || len(manifest.Actions) > 0 { //@TODO...ADD OUTPUT DATA SOURCES
 					err := manifest.WritePayload(cc.ProviderStoreProfile) //guarantees the payload is written to the manifest
 					if err != nil {
-						log.Printf("error writing payload for event %s: %s:\n", event.EventIdentifier, err)
+						recordFailure(fmt.Errorf("write payload for event %s: %w", event.EventIdentifier, err))
 						return
 					}
 				}
@@ -147,6 +167,9 @@ func (cc *CloudCompute) RunParallel(concurrency int) error {
 				jobID := uuid.New()
 
 				//add tags:
+				if manifest.Tags == nil {
+					manifest.Tags = make(map[string]string)
+				}
 				manifest.Tags[computeTag] = cc.ID.String()
 				manifest.Tags[eventTag] = event.ID.String()
 				manifest.Tags[manifestTag] = manifest.ManifestID.String()
@@ -187,14 +210,14 @@ func (cc *CloudCompute) RunParallel(concurrency int) error {
 				SubmissionIdMap: make(map[uuid.UUID]string),
 			})
 			if err != nil {
-				log.Printf("error submitting job for event %s: %s:\n", event.EventIdentifier, err)
+				recordFailure(fmt.Errorf("submit event %s: %w", event.EventIdentifier, err))
 				return //@TODO what happens if a set submit ok then one fails?  How do we cancel? See notes below
 			}
 			if cc.JobStore != nil {
 				for _, job := range manifestJobs {
 					err := cc.JobStore.SaveJob(cc.ID, job.PayloadID, event.EventIdentifier, computeEventName, job)
 					if err != nil {
-						log.Printf("error saving job for event %s: %s:\n", event.EventIdentifier, err)
+						recordFailure(fmt.Errorf("save job for event %s: %w", event.EventIdentifier, err))
 						return //@TODO should we terminate everything if we cannot save to the compute store?
 					}
 				}
@@ -209,7 +232,66 @@ func (cc *CloudCompute) RunParallel(concurrency int) error {
 
 	} //end of event loop
 	cr.Wait()
-	return nil
+	return errors.Join(failures...)
+}
+
+// cloneSubmissionValue copies the mutable JSON-compatible payload graph without
+// a JSON roundtrip (which would change concrete numeric types). Struct private
+// scalar bookkeeping, including payloadID, is retained by value. Payloads must
+// be acyclic, as required by the existing JSON serialization contract.
+func cloneSubmissionValue(v reflect.Value) reflect.Value {
+	switch v.Kind() {
+	case reflect.Interface:
+		if v.IsNil() {
+			return reflect.Zero(v.Type())
+		}
+		r := reflect.New(v.Type()).Elem()
+		r.Set(cloneSubmissionValue(v.Elem()))
+		return r
+	case reflect.Pointer:
+		if v.IsNil() {
+			return reflect.Zero(v.Type())
+		}
+		r := reflect.New(v.Type().Elem())
+		r.Elem().Set(cloneSubmissionValue(v.Elem()))
+		return r
+	case reflect.Map:
+		if v.IsNil() {
+			return reflect.Zero(v.Type())
+		}
+		r := reflect.MakeMapWithSize(v.Type(), v.Len())
+		iter := v.MapRange()
+		for iter.Next() {
+			r.SetMapIndex(iter.Key(), cloneSubmissionValue(iter.Value()))
+		}
+		return r
+	case reflect.Slice:
+		if v.IsNil() {
+			return reflect.Zero(v.Type())
+		}
+		r := reflect.MakeSlice(v.Type(), v.Len(), v.Len())
+		for i := 0; i < v.Len(); i++ {
+			r.Index(i).Set(cloneSubmissionValue(v.Index(i)))
+		}
+		return r
+	case reflect.Struct:
+		r := reflect.New(v.Type()).Elem()
+		r.Set(v)
+		for i := 0; i < v.NumField(); i++ {
+			if v.Type().Field(i).IsExported() {
+				r.Field(i).Set(cloneSubmissionValue(v.Field(i)))
+			}
+		}
+		return r
+	case reflect.Array:
+		r := reflect.New(v.Type()).Elem()
+		for i := 0; i < v.Len(); i++ {
+			r.Index(i).Set(cloneSubmissionValue(v.Index(i)))
+		}
+		return r
+	default:
+		return v
+	}
 }
 
 // Requests the status of a given compute at the COMPUTE, EVENT, or JOB level

```
</details>
