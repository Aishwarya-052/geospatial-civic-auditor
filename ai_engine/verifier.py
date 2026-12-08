"""Simple image checks for verifying civic issue resolutions."""

import cv2
import numpy as np


IMAGE_SIZE = (600, 600)
MIN_SCENE_SIMILARITY_PERCENT = 20.0
MIN_DEFECT_REDUCTION_PERCENT = 25.0


def _decode_and_resize(image_bytes: bytes) -> np.ndarray | None:
    """Decode an uploaded image as grayscale and standardize its dimensions."""
    encoded_image = np.frombuffer(image_bytes, dtype=np.uint8)
    grayscale_image = cv2.imdecode(encoded_image, cv2.IMREAD_GRAYSCALE)
    if grayscale_image is None:
        return None

    return cv2.resize(grayscale_image, IMAGE_SIZE, interpolation=cv2.INTER_AREA)


def _center_edge_density(grayscale_image: np.ndarray) -> float:
    """Measure the share of edge pixels in the central half of an image."""
    height, width = grayscale_image.shape
    center_region = grayscale_image[
        height // 4 : 3 * height // 4,
        width // 4 : 3 * width // 4,
    ]
    edges = cv2.Canny(center_region, threshold1=100, threshold2=200)
    return float(np.count_nonzero(edges) / edges.size)


def _result(
    verified: bool,
    scene_similarity_score: float,
    defect_reduction_percent: float,
    reason: str,
) -> dict[str, bool | float | str]:
    return {
        "verified": verified,
        "scene_similarity_score": float(scene_similarity_score),
        "defect_reduction_percent": float(defect_reduction_percent),
        "reason": reason,
    }


def verify_before_after(before_bytes: bytes, after_bytes: bytes) -> dict:
    """Compare two photos to check the location and whether the defect was removed.

    ORB descriptors check that both photos show the same street scene. Canny edge
    density in the center region then estimates whether the damaged area is smoother.
    """
    before_image = _decode_and_resize(before_bytes)
    after_image = _decode_and_resize(after_bytes)
    if before_image is None or after_image is None:
        return _result(
            False,
            0.0,
            0.0,
            "INVALID_IMAGE: Before and after photos must be readable image files.",
        )

    # Ignore the center defect area so its removal does not lower the scene score.
    feature_mask = np.full(IMAGE_SIZE[::-1], 255, dtype=np.uint8)
    feature_mask[150:450, 150:450] = 0

    # Match background ORB descriptors; the fraction of close matches is the scene score.
    orb = cv2.ORB_create()
    _, before_descriptors = orb.detectAndCompute(before_image, feature_mask)
    _, after_descriptors = orb.detectAndCompute(after_image, feature_mask)
    if before_descriptors is None or after_descriptors is None:
        scene_similarity_score = 0.0
    else:
        matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        matches = matcher.match(before_descriptors, after_descriptors)
        good_matches = [match for match in matches if match.distance < 50]
        scene_similarity_score = (
            100.0 * len(good_matches) / len(matches) if matches else 0.0
        )

    if scene_similarity_score < MIN_SCENE_SIMILARITY_PERCENT:
        return _result(
            False,
            scene_similarity_score,
            0.0,
            "LOCATION_MISMATCH: After photo does not match the original street background.",
        )

    before_edge_density = _center_edge_density(before_image)
    after_edge_density = _center_edge_density(after_image)
    if before_edge_density == 0:
        return _result(
            False,
            scene_similarity_score,
            0.0,
            "DEFECT_NOT_REMOVED: The before photo has no measurable center-region edges.",
        )

    defect_reduction_percent = (
        (before_edge_density - after_edge_density) / before_edge_density * 100.0
    )
    if defect_reduction_percent < MIN_DEFECT_REDUCTION_PERCENT:
        return _result(
            False,
            scene_similarity_score,
            defect_reduction_percent,
            "DEFECT_NOT_REMOVED: Center-region edge density did not drop by at least 25%.",
        )

    return _result(
        True,
        scene_similarity_score,
        defect_reduction_percent,
        "VERIFIED: The street scene matches and center-region edge density dropped sufficiently.",
    )
