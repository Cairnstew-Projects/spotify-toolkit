pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Caelestia.Config
import qs.components
import qs.services

ColumnLayout {
    id: root

    property real rating: 0
    property bool hasRating: false
    property bool busy: false
    property string label: ""

    signal rateRequested(int score)

    spacing: Tokens.spacing.extraSmall

    StyledText {
        Layout.fillWidth: true
        visible: root.label.length > 0
        text: root.label
        color: Colours.palette.m3onSurfaceVariant
        font: Tokens.font.label.small
        elide: Text.ElideRight
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: Tokens.spacing.extraSmall / 2

        Repeater {
            model: 10

            delegate: Item {
                id: button

                required property int index

                readonly property int score: index + 1
                readonly property bool selected: root.hasRating && Math.round(root.rating) === score
                readonly property bool active: root.hasRating && root.rating >= score - 0.5

                Layout.fillWidth: true
                Layout.preferredHeight: 28
                implicitWidth: 28
                implicitHeight: 28

                StyledRect {
                    anchors.fill: parent
                    radius: Tokens.rounding.full
                    color: button.selected
                        ? Colours.palette.m3primary
                        : button.active
                            ? Colours.palette.m3primaryContainer
                            : Colours.palette.m3surfaceContainerHighest
                    opacity: root.busy ? 0.5 : 1

                    Behavior on color {
                        CAnim {}
                    }
                }

                StateLayer {
                    anchors.fill: parent
                    disabled: root.busy
                    color: button.selected
                        ? Colours.palette.m3onPrimary
                        : Colours.palette.m3onSurfaceVariant
                    onClicked: root.rateRequested(button.score)
                }

                StyledText {
                    anchors.centerIn: parent
                    text: button.score
                    color: button.selected
                        ? Colours.palette.m3onPrimary
                        : button.active
                            ? Colours.palette.m3onPrimaryContainer
                            : Colours.palette.m3onSurfaceVariant
                    font: Tokens.font.label.small
                }
            }
        }
    }
}
