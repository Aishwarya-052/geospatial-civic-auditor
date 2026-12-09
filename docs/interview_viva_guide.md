# Interview and Viva Guide

This guide explains the main algorithms used in the Geo-Spatial Civic Auditor and
provides concise answers to common technical questions.

## 1. Haversine distance

The backend's `haversine_distance_meters` function measures the great-circle
distance between two latitude/longitude coordinates. It accounts for Earth's
curvature, which a flat-grid distance formula does not.

### Formula

For coordinates `(lat1, lon1)` and `(lat2, lon2)` in radians:

```text
dLat = lat2 - lat1
dLon = lon2 - lon1
a = sin²(dLat / 2)
    + cos(lat1) × cos(lat2) × sin²(dLon / 2)
c = 2 × asin(√a)
distance = R × c
```

`R` is the mean Earth radius, represented in the backend as `6,371,000` meters.
The result is an approximate surface distance, suitable for the 15-meter
deduplication and 10-meter contractor checks.

### How the implementation maps to the formula

Here is the calculation in the same order as the backend code:

```python
latitude_delta = radians(latitude_b - latitude_a)
longitude_delta = radians(longitude_b - longitude_a)
latitude_a_radians = radians(latitude_a)
latitude_b_radians = radians(latitude_b)

haversine = (
    sin(latitude_delta / 2) ** 2
    + cos(latitude_a_radians)
    * cos(latitude_b_radians)
    * sin(longitude_delta / 2) ** 2
)
distance = 2 * EARTH_RADIUS_METERS * asin(sqrt(min(1.0, haversine)))
```

- The first two lines calculate coordinate differences. `radians(...)` converts
  from degrees because Python's trigonometric functions expect radians.
- The next two lines convert each latitude for the cosine adjustment.
- The `sin(... / 2) ** 2` terms and product of latitude cosines calculate
  `haversine`, the formula's `a` value.
- `min(1.0, haversine)` protects the square root from a small floating-point
  overshoot.
- `2 * asin(sqrt(...))` calculates the central angle `c`; multiplying by Earth's
  radius converts it into meters.

During report submission, the backend queries open tickets in the same category,
measures their distances, and merges the report into the nearest ticket at or
below 15 meters. Otherwise it inserts a new master ticket.

## 2. Compass wrap-around

Compass bearings are circular. For example, 359° and 1° are two degrees apart,
not 358° apart. The backend calculates the smallest signed difference and then
takes its absolute value:

```python
abs((bearing_a - bearing_b + 180) % 360 - 180)
```

Read the expression from inside to outside: subtract the headings to get a raw
difference; add 180° to center it around a full circle; `% 360` wraps it into
`[0, 360)`; subtract 180° to get the shortest signed difference in
`[-180, 180)`; and `abs(...)` makes it non-negative. For example, 359° versus
1° produces 2°. Resolution rejects a result greater than 35°.

## 3. ORB keypoint matching

ORB means Oriented FAST and Rotated BRIEF. It detects distinctive image
keypoints and describes the local appearance around each point. The verifier:

1. Decodes the uploaded byte strings as grayscale images.
2. Resizes each image to 600 × 600 pixels so feature and region sizes are
   consistent.
3. Masks out the center area during feature extraction. This makes the scene
   comparison focus on the surrounding street background rather than the defect
   that is expected to change.
4. Uses `cv2.ORB_create().detectAndCompute(...)` to find keypoints and binary
   descriptors.
5. Uses `cv2.BFMatcher(cv2.NORM_HAMMING)` to compare binary descriptors. Hamming
   distance counts differing bits, which is appropriate for ORB's binary
   descriptors.
6. Keeps matches with distance below 50 and computes:

   ```text
   scene similarity (%) = close matches / all matches × 100
   ```

The central matching code is:

```python
orb = cv2.ORB_create()
_, before_descriptors = orb.detectAndCompute(before_image, feature_mask)
_, after_descriptors = orb.detectAndCompute(after_image, feature_mask)
matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
matches = matcher.match(before_descriptors, after_descriptors)
good_matches = [match for match in matches if match.distance < 50]
score = 100.0 * len(good_matches) / len(matches)
```

The first line creates an ORB detector. The next two find feature descriptors
outside the masked center. The matcher is configured for Hamming distance, then
pairs the descriptors from both photos. The list comprehension filters out
pairs whose bit-distance is 50 or more. The final line turns the fraction of
close pairs into a percentage. The real function handles absent descriptors or
matches by returning a score of zero instead of dividing by zero.

If that score is below 20%, the verifier returns a location-mismatch result.
This is a simple similarity heuristic, not GPS-grade proof that two pictures
were taken at precisely the same location.

## 4. Canny edge density

The defect check measures edge density in the center 50% of each grayscale
image. The central crop is the middle half of the width and height. Canny edge
detection (`cv2.Canny`) marks strong intensity boundaries as edge pixels.

```text
edge density = number of non-zero edge pixels / number of pixels in crop
reduction (%) = (before density - after density) / before density × 100
```

In the backend code, `height // 4 : 3 * height // 4` and
`width // 4 : 3 * width // 4` select the middle half on each axis. `cv2.Canny`
returns an edge image where edge pixels are non-zero. `np.count_nonzero` counts
those pixels, and dividing by `edges.size` normalizes the count for the crop
area. The reduction formula reports a relative drop, not percentage points
between the raw densities.

A textured pothole or pile may add many boundaries. If the repair smooths that
area, the after photo should have a lower edge density. The verifier accepts a
reduction of at least 25%. A negative reduction means the after region has more
edges. If the before image has zero measurable edges, the percentage is
undefined, so verification is rejected rather than dividing by zero.

This is an explainable image heuristic; lighting, camera angle, image quality,
and naturally textured surfaces can affect its score.

## 5. SQLite persistence and API behavior

`backend/main.py` uses Python's built-in `sqlite3` module. On startup it creates
the `tickets` table and a small index if they do not already exist. Each API
operation opens a short-lived connection. Reporting starts a `BEGIN IMMEDIATE`
transaction before selecting candidate tickets, then performs an `UPDATE` or
`INSERT`. This prevents two simultaneous report requests from both inserting a
duplicate within one SQLite database. `civic_auditor.db` is stored in the
repository root and excluded from Git.

The repair endpoint validates distance and bearing before reading images. It
changes the stored ticket to `VERIFIED_CLOSED` only if the image verifier also
accepts both checks.

## Likely technical interview / college viva questions

1. **Why use Haversine instead of Euclidean distance?**  
   Latitude and longitude describe positions on a curved Earth. Haversine
   calculates a great-circle surface distance and returns meters, which is more
   appropriate for geographic thresholds.

2. **Why convert coordinates from degrees to radians?**  
   Python's `sin`, `cos`, and `asin` functions use radians. Feeding them degree
   values would produce incorrect distances.

3. **How does the system decide whether to merge a new report?**  
   It searches open tickets with the same category, calculates each exact
   Haversine distance, and merges with the nearest ticket if it is within
   15 meters. Otherwise it inserts a new ticket.

4. **How does the priority escalation work?**  
   The report count maps directly to priority: one is `NORMAL`, two is `MEDIUM`,
   and three or more is `HIGH`.

5. **How do you correctly compare bearings near 0° and 360°?**  
   The modulo expression wraps the difference to the shortest signed angular
   interval. That makes 359° versus 1° equal to 2°, not 358°.

6. **What are ORB descriptors, and why use Hamming distance?**  
   ORB creates binary descriptions of local image features. Hamming distance
   counts differing bits, so it is a natural and efficient comparison metric
   for those binary descriptors.

7. **What does the scene similarity score represent?**  
   It is the percentage of descriptor matches whose Hamming distance is under
   50. A score below 20% is treated as an inconsistent street background.

8. **How does Canny edge density help check a repair?**  
   Canny marks image boundaries. Dividing edge pixels by all pixels in the
   center crop gives a normalized texture measure; the after image must reduce
   that density by at least 25%.

9. **Why is the center region excluded from ORB matching but used for edge checks?**  
   The defect area is expected to change after repair, so including it could
   lower the background match score. The central crop is then measured
   separately to check whether the defect area became smoother.

10. **How are tickets retained after the server restarts?**  
    Ticket fields are inserted and updated in a SQLite file on disk. A new
    backend process reconnects to the same file and queries its existing table
    instead of recreating an in-memory list.
