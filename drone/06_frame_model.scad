// ============================================================
// Parametric Quadcopter Frame — Draft v0.1
// Open in OpenSCAD (free, openscad.org) to view/render/export STL.
// Adjust the parameters below for your motor size / arm length.
// This is a simple X-frame design meant as a starting point for
// 3D printing or as a DXF reference for cutting from carbon/G10 plate.
// ============================================================

/* ---------------- Parameters ---------------- */
arm_length        = 110;   // center-to-motor-mount distance, mm
arm_width         = 16;    // mm
plate_thickness   = 4;     // mm
center_plate_size = 70;    // mm, square center plate side length
motor_bolt_circle = 16;    // mm diameter, standard 2204/2306-class motor
motor_bolt_dia    = 3;     // M3 bolts
motor_mount_hole_count = 4;
arm_count         = 4;     // quad
standoff_dia      = 6;     // mm, corner standoff holes for FC stack
standoff_hole_dia = 3;     // M3

/* ---------------- Center plate ---------------- */
module center_plate() {
    difference() {
        // Octagon-ish center plate (square with clipped corners) for
        // better arm integration than a plain square
        linear_extrude(height = plate_thickness)
            offset(r = 6) offset(r = -6)
            square([center_plate_size, center_plate_size], center = true);

        // Standoff mounting holes (4 corners, for FC stack)
        for (x = [-1, 1]) {
            for (y = [-1, 1]) {
                translate([x * (center_plate_size/2 - 10),
                           y * (center_plate_size/2 - 10), -1])
                    cylinder(h = plate_thickness + 2, d = standoff_hole_dia, $fn = 20);
            }
        }

        // Center weight-reduction hole
        translate([0, 0, -1])
            cylinder(h = plate_thickness + 2, d = center_plate_size * 0.4, $fn = 40);
    }
}

/* ---------------- Single arm ---------------- */
module arm(angle) {
    rotate([0, 0, angle])
    difference() {
        union() {
            // Arm body: tapered rectangle from center plate to motor mount
            hull() {
                translate([center_plate_size/2 - 10, 0, 0])
                    cylinder(h = plate_thickness, d = arm_width, $fn = 30);
                translate([arm_length, 0, 0])
                    cylinder(h = plate_thickness, d = arm_width * 0.8, $fn = 30);
            }
        }

        // Motor mounting bolt pattern at arm tip
        for (i = [0:motor_mount_hole_count - 1]) {
            a = i * 360 / motor_mount_hole_count + 45;
            translate([arm_length + (motor_bolt_circle/2) * cos(a),
                       (motor_bolt_circle/2) * sin(a), -1])
                cylinder(h = plate_thickness + 2, d = motor_bolt_dia, $fn = 20);
        }

        // Center motor shaft clearance hole
        translate([arm_length, 0, -1])
            cylinder(h = plate_thickness + 2, d = 8, $fn = 30);

        // Weight-reduction slot down the arm
        translate([center_plate_size/2 + 5, 0, -1])
            hull() {
                cylinder(h = plate_thickness + 2, d = arm_width * 0.35, $fn = 20);
                translate([arm_length - center_plate_size/2 - 25, 0, 0])
                    cylinder(h = plate_thickness + 2, d = arm_width * 0.35, $fn = 20);
            }
    }
}

/* ---------------- Assembly ---------------- */
module frame() {
    center_plate();
    for (i = [0:arm_count - 1]) {
        arm(i * 360 / arm_count + 45); // 45 deg offset = X-frame orientation
    }
}

frame();

/* ---------------- Notes ----------------
 * - For 3D printing: PETG or nylon recommended over PLA (PLA gets brittle
 *   and can crack on hard landings). Print arms with lines running along
 *   the arm's length (natural layer orientation) for best impact strength.
 * - For CNC/laser cut from carbon fiber or G10 plate: export as DXF
 *   (File > Export > Export as DXF in OpenSCAD, 2D projection) instead of
 *   STL, and skip the 3D extrusion — flat plate frames are lighter and
 *   stronger than printed ones for a given weight.
 * - Motor bolt circle (motor_bolt_circle) MUST match your actual motor's
 *   mounting hole pattern — check motor datasheet before printing/cutting.
 * - This is a first-draft geometry only — no stress analysis has been done.
 *   Arm thickness/width should be validated against your actual takeoff
 *   weight before trusting it in flight (thin printed arms are a common
 *   cause of in-flight arm flex / oscillation).
 */
