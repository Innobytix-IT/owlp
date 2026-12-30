<?php
/**
 * Ilija WASM MVP - API Proxy
 * Leitet Anfragen vom Browser an KI-Provider weiter (löst CORS-Problem).
 * API-Keys werden vom Nutzer mitgesendet und nicht gespeichert.
 */

header('Content-Type: application/json');
header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: POST, OPTIONS');
header('Access-Control-Allow-Headers: Content-Type');

if ($_SERVER['REQUEST_METHOD'] === 'OPTIONS') {
    http_response_code(200);
    exit();
}

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    http_response_code(405);
    echo json_encode(['error' => 'Nur POST erlaubt']);
    exit();
}

$input = json_decode(file_get_contents('php://input'), true);

if (!$input) {
    http_response_code(400);
    echo json_encode(['error' => 'Ungültiger JSON-Body']);
    exit();
}

$provider = $input['provider'] ?? '';
$api_key  = $input['api_key'] ?? '';
$payload  = $input['payload'] ?? [];

if (empty($provider) || empty($api_key) || empty($payload)) {
    http_response_code(400);
    echo json_encode(['error' => 'provider, api_key und payload sind erforderlich']);
    exit();
}

function call_api($url, $headers, $payload) {
    $ch = curl_init($url);
    curl_setopt($ch, CURLOPT_RETURNTRANSFER, true);
    curl_setopt($ch, CURLOPT_POST, true);
    curl_setopt($ch, CURLOPT_POSTFIELDS, json_encode($payload));
    curl_setopt($ch, CURLOPT_HTTPHEADER, $headers);
    curl_setopt($ch, CURLOPT_TIMEOUT, 60);
    curl_setopt($ch, CURLOPT_SSL_VERIFYPEER, true);
    $response = curl_exec($ch);
    $http_code = curl_getinfo($ch, CURLINFO_HTTP_CODE);
    $error = curl_error($ch);
    curl_close($ch);
    return [$response, $http_code, $error];
}

switch ($provider) {
    case 'anthropic':
        $url = 'https://api.anthropic.com/v1/messages';
        $headers = [
            'Content-Type: application/json',
            'x-api-key: ' . $api_key,
            'anthropic-version: 2023-06-01'
        ];
        break;

    case 'openai':
        $url = 'https://api.openai.com/v1/chat/completions';
        $headers = [
            'Content-Type: application/json',
            'Authorization: Bearer ' . $api_key
        ];
        break;

    case 'google':
        $model = $payload['model'] ?? 'gemini-2.5-flash';
        unset($payload['model']);
        $url = 'https://generativelanguage.googleapis.com/v1beta/models/' . $model . ':generateContent?key=' . $api_key;
        $headers = ['Content-Type: application/json'];
        break;

    default:
        http_response_code(400);
        echo json_encode(['error' => 'Unbekannter Provider: ' . $provider]);
        exit();
}

[$response, $http_code, $curl_error] = call_api($url, $headers, $payload);

if ($curl_error) {
    http_response_code(500);
    echo json_encode(['error' => 'Verbindungsfehler: ' . $curl_error]);
    exit();
}

http_response_code($http_code);
echo $response;
