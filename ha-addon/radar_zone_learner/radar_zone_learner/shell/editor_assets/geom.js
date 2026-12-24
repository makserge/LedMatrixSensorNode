// The pose transform (part C); must equal core/mapgeom.py, see POSE_VECTORS in tests/editor_fixtures.py.
// Radar metres -> map centimetres. heading 0 = up, 90 = right. Not mirrored: the radar's +x is at its left hand.
function toMap(pose, xM, yM) {
  const h = pose.heading_deg * Math.PI / 180, s = Math.sin(h), c = Math.cos(h), u = pose.mirror ? -xM : xM;
  return [pose.x_cm + 100 * (-u * c + yM * s), pose.y_cm + 100 * (-u * s - yM * c)];
}

export { toMap };
