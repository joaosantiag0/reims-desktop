// Slideshow do instalador (slideshowAPI 1) — o Calamares aborta se o branding
// declara `slideshow` e o arquivo não existe.
import QtQuick 2.0
import calamares.slideshow 1.0

Presentation {
    id: presentation

    Slide {
        Column {
            anchors.centerIn: parent
            spacing: 18

            Image {
                anchors.horizontalCenter: parent.horizontalCenter
                source: "logo.png"
                width: 200
                height: 200
                fillMode: Image.PreserveAspectFit
                smooth: true
            }

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Reims Desktop 24.04 LTS"
                color: "#F1F5F9"
                font.pixelSize: 22
                font.bold: true
            }

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                text: "Instalando..."
                color: "#94A3B8"
                font.pixelSize: 15
            }
        }
    }
}
